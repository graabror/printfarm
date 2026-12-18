"""Start rules in 1.0.16: the simple rule read back, every rack (simulated too), power circuits, every
combination of the rules, unknown status, a restart, and stored rules that survive the update.
docs/features/queue-and-start.md, "Start rules"."""
from __future__ import annotations

import asyncio
import itertools
import json

import pytest

from app.domain import jobs as J
from app.domain.circuits import DEFAULT_DRAW_W, UNKNOWN_MODEL_W, Circuits
from app.domain.scheduler import START_GRACE_S, GroupRule, StartRules, StartScheduler, load_rules, readback, save_rules
from app.domain.status import PrintState
from app.features import BY_NAME, FEATURES, Features
from app.i18n import Msg
from tests.conftest import csrf_of, login, wait_until
from tests.test_jobs import Env
from tests.test_web_jobs import web  # noqa: F401  (fixture)

pytestmark = pytest.mark.anyio
AT_TEMP = dict(nozzle_temp=219.0, nozzle_target=220.0, bed_temp=60.0, bed_target=60.0)


def _circuits(e, *, on=True, fuse=10, pct=80, racks=("A",), draws=None):
    c = Circuits(e.db, feature_on=lambda: on)
    c.save_circuit(None, name="Wall socket", fuse_a=fuse, limit_pct=pct, racks=list(racks), user="t")
    if draws:
        c.set_draws(draws, "t")
    return c


def _sched(e, rules, *, racks=None, circuits=None):
    racks = {"p1s": "A", "core": "A"} if racks is None else racks
    s = StartScheduler(e.db, e.m, rack_of=lambda pid: racks.get(pid), circuits=circuits)
    s.rules = rules
    return s


async def _push(e, pid, state, **kw):
    e.ctl(pid).push(state=state, **kw)
    await wait_until(lambda: e.m.view(pid)["fields"]["state"]["value"] == state.value)


# --- the simple rule, read back ---------------------------------------------------------------------
def test_readback_in_plain_words():
    r = StartRules(batch_on=True, batch_n=3, batch_gap_min=2)
    (m,) = readback(r, 30)
    assert m.key == "rules.readback" and m.params == {"p": 30, "min": "18", "n": 3, "gap": "2"}
    assert readback(StartRules(batch_on=False), 30)[0].key == "rules.readback.at_once"
    assert readback(StartRules(batch_on=True, batch_n=40), 30)[0].key == "rules.readback.at_once"
    assert readback(r, 0)[0].params["p"] == 30  # no printers yet: an example farm of 30
    heat = readback(StartRules(batch_on=True, heat_on=True, heat_n=4), 10)
    assert [m.key for m in heat] == ["rules.readback", "rules.readback.heat"]


# --- power circuits -----------------------------------------------------------------------------------
def test_circuits_are_off_by_default_and_a_feature():
    assert "power_circuits" in FEATURES
    assert BY_NAME["power_circuits"].new is False and BY_NAME["power_circuits"].before is False


async def test_circuit_waits_only_while_heating_and_only_when_on(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        # 10 A at 50 % = 1150 W. The P1S (1100 W) heating leaves no room for the CORE One (240 W).
        c = _circuits(e, pct=50)
        s = _sched(e, StartRules(batch_on=False), circuits=c)
        assert s.check("core") is None  # nothing heats
        await _push(e, "p1s", PrintState.PREPARING)
        w = s.check("core")
        assert w is not None and w.reason.key == "sched.wait.circuit" and w.circuit == "Wall socket"
        assert w.reason.params == {"circuit": "Wall socket", "used": 1100, "limit": 1150, "need": 240, "n": 1}
        assert w.at is None
        await _push(e, "p1s", PrintState.PRINTING, **AT_TEMP)  # at temperature: draws far less
        assert s.check("core") is None
        await _push(e, "p1s", PrintState.PREPARING)
        c._feature_on = lambda: False
        c.forget_feature()
        assert s.check("core") is None  # the feature off: no circuit rule


async def test_unknown_status_counts_as_heating_on_a_circuit(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), circuits=_circuits(e, pct=50))
        e.ctl("p1s").drop(reachable=False)  # never started by the app, but no one knows what it does
        await wait_until(lambda: e.m.view("p1s")["connection"] != "CONNECTED")
        w = s.check("core")
        # counted as heating, and named, so a person can act (quality review L1)
        assert w.reason.key == "sched.wait.circuit_off"
        assert (w.reason.params["off"], w.reason.params["names"]) == (1, e.m.configs["p1s"].short_name or "P1S")
        s.in_maintenance = lambda pid: pid == "p1s"  # taken out by a person: 0 W
        assert s.check("core") is None


async def test_printing_without_temperatures_counts_as_heating_idle_does_not(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), circuits=_circuits(e, pct=50))
        assert s.hot_by_status("p1s") is False  # idle, no temperatures reported
        await _push(e, "p1s", PrintState.PRINTING)
        assert s.hot_by_status("p1s") is True
        await _push(e, "p1s", PrintState.IDLE, nozzle_temp=25.0, nozzle_target=220.0)  # preheat from the screen
        assert s.hot_by_status("p1s") is True


async def test_printer_larger_than_its_circuit_says_so(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        c = _circuits(e, draws={"P1S": 2000})  # 10 A at 80 % = 1840 W
        s = _sched(e, StartRules(batch_on=False), circuits=c)
        w = s.check("p1s")
        assert w.reason.key == "sched.wait.circuit_small" and w.reason.params["need"] == 2000


async def test_rack_off_the_circuit_is_not_counted(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), racks={"p1s": "A", "core": "B"}, circuits=_circuits(e, pct=50))
        await _push(e, "p1s", PrintState.PREPARING)
        assert s.check("core") is None


async def test_started_by_the_app_counts_before_its_status_shows_it(clock, tmp_path):
    """A start just sent, while the printer still reports idle: it is about to heat."""
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), circuits=_circuits(e, pct=50))
        s.record("p1s")
        assert s.check("core").reason.key == "sched.wait.circuit"


async def test_starts_decided_in_one_round_count_against_the_circuit(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), circuits=_circuits(e, pct=50))
        now = clock()
        assert s.check("p1s", extra=[]) is None
        assert s.check("core", extra=[(now, "p1s")]).reason.key == "sched.wait.circuit"
        plan = s.plan([(1, "p1s"), (2, "core")])
        assert plan[1].reason.key == "sched.wait.ready"
        assert plan[2].reason.key == "sched.wait.circuit" and plan[2].circuit == "Wall socket"


async def test_heating_rule_counts_starts_decided_in_the_same_round(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False, heat_on=True, heat_n=1))
        assert s.check("p1s", extra=[]) is None
        assert s.check("core", extra=[(clock(), "p1s")]).reason.key == "sched.wait.heating"


def test_draw_table_defaults_and_edits(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "db.sqlite3"))
    c = Circuits(db, feature_on=lambda: True)
    assert (c.draw("P1S"), c.draw("X1C"), c.draw("P1P"), c.draw("H2S"), c.draw("H2D"), c.draw("CORE One")) == \
        (1100, 1100, 1100, 1800, 2200, 240)
    assert c.draw("Unheard of") == UNKNOWN_MODEL_W == 1100
    c.set_draws({"H2D": 2400, "MK4S": 300}, "t")
    c.set_draws({"P1S": DEFAULT_DRAW_W["P1S"]}, "t")  # the built-in value is not stored
    again = Circuits(db, feature_on=lambda: True)
    assert (again.draw("H2D"), again.draw("MK4S"), again.draw_w) == (2400, 300, {"H2D": 2400, "MK4S": 300})
    a = again.save_circuit(None, name="A", fuse_a=16, limit_pct=80, racks=["r1", "r2"], user="t")
    again.save_circuit(None, name="B", fuse_a=20, limit_pct=90, racks=["r2"], user="t")
    assert again.get(a).racks == ["r1"]  # a rack is on one circuit: it moved to B
    assert (again.get(a).limit_w, again.of_rack("r2").name, again.of_rack("r2").limit_w) == (2944, "B", 4140)
    with pytest.raises(ValueError):
        again.save_circuit(None, name="C", fuse_a=13, limit_pct=80, racks=[], user="t")
    with pytest.raises(ValueError):
        again.save_circuit(None, name="a", fuse_a=10, limit_pct=80, racks=[], user="t")  # the name is taken


# --- every combination of the rules ----------------------------------------------------------------
COMBOS = list(itertools.product([False, True], repeat=4))


@pytest.mark.parametrize("batch,rack,heat,circuit", COMBOS)
async def test_every_combination_of_rules(clock, tmp_path, batch, rack, heat, circuit):
    """One start (p1s) has just been sent and is heating. Each rule that is on would hold the next start
    (core, in the same rack and on the same circuit); with none on it goes."""
    async with Env(clock, tmp_path) as e:
        rules = StartRules(batch_on=batch, batch_n=1, batch_gap_min=10, heat_on=heat, heat_n=1,
                           groups={"A": GroupRule(rack, 1, 10)})
        s = _sched(e, rules, circuits=_circuits(e, on=circuit, pct=50))
        s.record("p1s")
        await _push(e, "p1s", PrintState.PREPARING)
        w = s.check("core")
        expected = [k for k, on in (("sched.wait.circuit", circuit), ("sched.wait.batch", batch),
                                    ("sched.wait.group", rack), ("sched.wait.heating", heat)) if on]
        if not expected:
            assert w is None
            return
        assert w is not None
        if len(expected) == 1:
            assert w.reason.key == expected[0]
        else:
            assert w.reason.key == "sched.wait.several"
            assert json.loads(w.reason.params["first"])["k"] == expected[0]
        assert (w.circuit == "Wall socket") is circuit
        # only time rules: the wait ends at a known time; heating and circuits wait for the printers
        assert (w.at is None) is (heat or circuit)
        # a forced start never asks the scheduler, so nothing here can hold it (jobs.schedule_tick)


# --- restart ---------------------------------------------------------------------------------------
async def test_a_restart_does_not_open_for_more_starts(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=10, heat_on=True, heat_n=1)
        save_rules(e.db, e.svc.scheduler.rules, "t")
        jid = await e.uploaded_job("p1s")
        await e.svc.start_or_queue(jid, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED)
        # the app restarts: a new scheduler reads the rules and the starts from the database
        circuits = _circuits(e, pct=50)
        fresh = StartScheduler(e.db, e.m, rack_of=lambda pid: "A", circuits=circuits)
        assert fresh.rules.batch_n == 1 and fresh.rules.heat_on
        w = fresh.check("core")
        assert w is not None and w.reason.key == "sched.wait.several"
        assert "p1s" in fresh.hot_now()  # started by the app and not at temperature: heating after the restart


async def test_right_after_a_restart_unknown_printers_hold_the_circuit(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.ctl("p1s").drop(reachable=False)
        await wait_until(lambda: e.m.view("p1s")["connection"] != "CONNECTED")
        fresh = StartScheduler(e.db, e.m, rack_of=lambda pid: "A", circuits=_circuits(e, pct=50))
        fresh.rules = StartRules(batch_on=False)
        assert fresh.check("core").reason.key == "sched.wait.circuit_off"


# --- stored rules survive the update -----------------------------------------------------------------
def test_rules_stored_by_1015_load_unchanged(tmp_path):
    """The JSON as 1.0.15 wrote it: every number and the per-rack rules are read back the same, and the new
    power circuits are off."""
    from app.db import Database
    db = Database(str(tmp_path / "db.sqlite3"))
    old = {"batch_on": True, "batch_n": 7, "batch_gap_min": 3.5, "heat_on": True, "heat_n": 9, "max_uploads": 6,
           "wait_after_min": 5.0, "transfer_tries": 4, "send_expire_min": 45.0, "door_open_min_s": 8.0,
           "groups": {"rack-1": {"on": True, "n": 2, "gap_min": 1.5}, "rack-2": {"on": False, "n": 3, "gap_min": 4}}}
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('start_rules', ?, 'x', 'x')",
               (json.dumps(old),))
    r = load_rules(db)
    assert r.to_dict() == {**old, "groups": {"rack-1": {"on": True, "n": 2, "gap_min": 1.5},
                                             "rack-2": {"on": False, "n": 3, "gap_min": 4.0}}}
    assert Features(db).on("power_circuits") is False
    assert Circuits(db).circuits == [] and Circuits(db).enabled() is False


def test_a_new_installation_gets_the_same_defaults_as_before(tmp_path):
    from app.db import Database
    r = load_rules(Database(str(tmp_path / "db.sqlite3")))
    assert (r.batch_on, r.batch_n, r.batch_gap_min, r.heat_on, r.heat_n, r.max_uploads) == (True, 3, 2.0, False, 5, 4)


# --- the pages --------------------------------------------------------------------------------------
def test_start_rules_page_lists_simulated_racks_and_keeps_their_rule(web):
    """Item 18: "No racks have been created" while the farm had simulated racks."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        c.app.state.racks.add_sim("Sim A")
        page = c.get("/admin/start-rules")
        assert "Sim A" in page.text and "There are no racks yet" not in page.text
        assert "printers take about" in page.text or "can all start at once" in page.text
        import hashlib
        k = hashlib.sha1(b"sim:Sim A").hexdigest()[:12]
        r = c.post("/admin/start-rules", data={"csrf": csrf_of(page.text), "batch_on": "1", "batch_n": "2",
                                              "batch_gap_min": "3", "heat_n": "3", "max_uploads": "2",
                                              f"g_{k}_on": "1", f"g_{k}_n": "1", f"g_{k}_gap": "4"})
        assert r.status_code == 200
        assert jobs.scheduler.rules.groups["sim:Sim A"] == GroupRule(True, 1, 4.0)
        assert load_rules(svc.db).groups["sim:Sim A"] == GroupRule(True, 1, 4.0)


def test_circuits_page_is_a_feature_and_saves(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        assert c.get("/admin/power-circuits").status_code == 404  # off by default
        page = c.get("/admin/start-rules")
        assert "Power circuits are switched off" not in page.text  # not finished: no hint to a feature not offered
        c.app.state.features.preview = frozenset({"power_circuits"})  # not finished: listed as for a tester
        assert "Power circuits are switched off" in c.get("/admin/start-rules").text
        feats = c.get("/admin/features")
        assert 'name="power_circuits"' in feats.text
        c.post("/admin/features", data={"csrf": csrf_of(feats.text), "power_circuits": "1", "stats": "1", "stock": "1",
                                        "slicing": "1", "feedback": "1"})
        c.app.state.racks.add_sim("Sim A")
        page = c.get("/admin/power-circuits")
        assert page.status_code == 200 and "Heating draw per model" in page.text
        import hashlib
        k = hashlib.sha1(b"sim:Sim A").hexdigest()[:12]
        r = c.post("/admin/power-circuits", data={"csrf": csrf_of(page.text), "name": "Wall", "fuse_a": "16",
                                           "limit_pct": "75", f"r_{k}": "1"}, follow_redirects=False)
        assert r.status_code == 303
        ci = jobs.scheduler.circuits.circuits[0]
        assert (ci.name, ci.fuse_a, ci.limit_pct, ci.racks, ci.limit_w) == ("Wall", 16, 75, ["sim:Sim A"], 2760)
        bad = c.post("/admin/power-circuits", data={"csrf": csrf_of(page.text), "name": "X", "fuse_a": "13"})
        assert bad.status_code == 400
        mk = hashlib.sha1(b"model:CORE One").hexdigest()[:12]
        c.post("/admin/power-circuits/draw", data={"csrf": csrf_of(page.text), f"w_{mk}": "300"})
        assert jobs.scheduler.circuits.draw("CORE One") == 300
        rules = c.get("/admin/start-rules").text
        assert "<meter" in rules and "Wall" in rules
        r = c.post(f"/admin/power-circuits/{ci.id}/delete", data={"csrf": csrf_of(page.text)}, follow_redirects=False)
        assert r.status_code == 303 and jobs.scheduler.circuits.circuits == []


# --- a forced start and the power circuit (security review 2026-12-09) ------------------------------
async def test_a_forced_start_still_waits_for_a_full_circuit(clock, tmp_path):
    """Driven round by round, with generous limits only on the simulated printer's status (once timed out on a
    loaded machine, quality 2026-12-10)."""
    slow = 30.0
    async with Env(clock, tmp_path) as e:
        circuits = _circuits(e, pct=50)  # 1150 W: the P1S (1100 W) heating leaves no room for the CORE One
        e.svc.scheduler.circuits = circuits
        e.svc.scheduler.rack_of = lambda pid: "A"
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=60)
        e.svc.hold_for_update = lambda: True  # the background loop stands still: this test drives every round
        e.ctl("p1s").push(state=PrintState.PREPARING)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "PREPARING", timeout=slow)
        jid = e.new_job("core")
        e.svc.begin_transfer(jid, "operatør")
        await wait_until(lambda: e.state(jid) == J.UPLOADED, timeout=slow, msg="transferred")
        e.svc.force_start(jid, "ola")
        for _ in range(3):  # however many rounds: the circuit holds it
            assert await e.svc.schedule_tick() == 0
        assert e.ctl("core").start_requests == [] and e.state(jid) == J.UPLOADED
        assert e.svc.queue_plan()[jid]["circuit"] == "Wall socket"
        # the circuit gets room: the next round sends the forced start, past the batch rule (60 min) as before
        e.ctl("p1s").push(state=PrintState.PRINTING, **AT_TEMP)
        await wait_until(lambda: e.m.view("p1s")["fields"]["state"]["value"] == "PRINTING", timeout=slow)
        e.ctl("core").push(state=PrintState.IDLE)
        await wait_until(lambda: e.svc.start_blockers(e.svc.get(jid)) == [], timeout=slow, msg="core fresh")
        assert await e.svc.schedule_tick() == 1
        await asyncio.gather(*list(e.svc._tasks))  # the start task itself, to its end
        assert len(e.ctl("core").start_requests) == 1
        assert e.state(jid) in (J.START_REQUESTED, J.START_ACKED, J.START_OBSERVED)


async def test_a_forced_start_on_no_circuit_skips_the_rules_as_before(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=60)
        e.svc.scheduler.record("p1s")  # a start just now: the batch rule would wait an hour
        jid = await e.uploaded_job("core")
        e.svc.force_start(jid, "ola")
        await wait_until(lambda: e.state(jid) == J.START_OBSERVED, msg="forced start")


def test_job_page_does_not_offer_start_anyway_while_the_circuit_is_full(web):
    from tests.test_web_jobs import upload, wait_state
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        circuits = Circuits(svc.db, feature_on=lambda: True)
        circuits.save_circuit(None, name="Bench", fuse_a=10, limit_pct=10, racks=["A"], user="t")  # 230 W
        jobs.scheduler.circuits = circuits
        jobs.scheduler.rack_of = lambda pid: "A"
        r = upload(c, tmp)
        jid = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/jobs/{jid}").text
        c.post(f"/jobs/{jid}/transfer", data={"csrf": csrf_of(page)})
        wait_state(c, jid, "UPLOADED")
        page = c.get(f"/jobs/{jid}").text
        c.post(f"/jobs/{jid}/start", data={"csrf": csrf_of(page), "plate_confirmed": "ja"})
        page = c.get(f"/jobs/{jid}").text
        assert "Power circuit Bench is full" in page  # the CORE One's 240 W never fit in 230 W
        assert f'action="/jobs/{jid}/force"' not in page


def test_attention_hides_force_start_while_the_circuit_is_full(web):
    from app.i18n import Msg
    svc, factory, jobs, c, tmp = web
    with c:
        login(c)
        jobs.requests.hold_for = lambda pid: Msg("hold.started_other")  # a held printer: Attention offers Force start
        circuits = Circuits(svc.db, feature_on=lambda: True)
        jobs.scheduler.circuits = circuits
        jobs.scheduler.rack_of = lambda pid: "A"
        page = c.get("/attention").text
        assert 'action="/requests/force"' in page  # no circuit yet: the button is there
        circuits.save_circuit(None, name="Bench", fuse_a=10, limit_pct=10, racks=["A"], user="t")  # 230 W < 240 W
        page = c.get("/attention").text
        assert "Power circuit Bench is full" in page
        assert 'action="/requests/force"' not in page



# --- quality review 2026-12-09: M1 (one walk per round), P1 (decided starts count at once) ----------
async def test_a_round_walks_the_printers_once_not_once_per_queued_job(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=False), circuits=_circuits(e, fuse=20, pct=100))  # room for several
        calls = {"status": 0, "map": 0}
        real_status, real_map = s.hot_by_status, s._circuit_map

        def status(pid):
            calls["status"] += 1
            return real_status(pid)

        def cmap():
            calls["map"] += 1
            return real_map()
        s.hot_by_status, s._circuit_map = status, cmap
        queued = [(i, "p1s" if i % 2 else "core") for i in range(400)]
        s.plan(queued)
        assert calls == {"status": 2, "map": 1}  # two printers, read once for 400 queued jobs
        ctx = s.round()
        for _, pid in queued:  # the real round: one view, 400 checks
            s.check(pid, extra=[], ctx=ctx)
        assert calls["status"] == 4 and calls["map"] == 2
        builds = s._map_cache
        s.round()
        assert s._map_cache is builds  # nothing moved: the map is kept


def test_a_round_with_1000_printers_and_1000_queued_is_fast(tmp_path):
    """Quality review M1: 1000 printers on 63 circuits and 1000 queued jobs took 0.65 s a round."""
    import time
    from types import SimpleNamespace
    from app.db import Database
    from app.domain.status import Connection, Freshness

    class Field:
        def __init__(self, v):
            self.known, self.value = True, v

    class Snap:
        connection = Connection.CONNECTED

        def get(self, k):
            return Field({"state": PrintState.IDLE}.get(k, 0))

    class Manager:
        config_version = 1
        configs = {f"p{i}": SimpleNamespace(model="P1S", short_name=f"{i}", name=f"p{i}") for i in range(1000)}

        def clock(self):
            return 1000.0

        def snapshot(self, pid):
            return Snap()

        def freshness(self, pid):
            return Freshness.FRESH

    db = Database(str(tmp_path / "db.sqlite3"))
    c = Circuits(db, feature_on=lambda: True)
    for n in range(63):
        c.save_circuit(None, name=f"C{n}", fuse_a=16, limit_pct=80, racks=[f"r{n}"], user="t")
    rack_of = {f"p{i}": f"r{i % 63}" for i in range(1000)}.get
    s = StartScheduler(db, Manager(), rack_of=rack_of, circuits=c)
    s.rules = StartRules(batch_on=False)
    queued = [(i, f"p{i}") for i in range(1000)]
    best = 9.0
    for _ in range(3):
        t0 = time.perf_counter()
        ctx = s.round()
        decided = []
        for _, pid in queued:
            if s.check(pid, extra=decided, ctx=ctx, extra_recorded=True) is None:
                decided.append((1000.0, pid))
        s.plan(queued)
        best = min(best, time.perf_counter() - t0)
    assert len(decided) == 63 * 2  # 2944 W per circuit: two P1S of 1100 W each
    assert best < 0.15, best  # a real round and the display plan together; was 0.65 s


async def test_a_start_the_queue_decided_counts_before_it_is_recorded(clock, tmp_path):
    async with Env(clock, tmp_path) as e:
        s = _sched(e, StartRules(batch_on=True, batch_n=1, batch_gap_min=10))
        s.decide("p1s", clock())  # the queue decided; its task has not reached record() yet
        assert s.check("core").reason.key == "sched.wait.batch"  # a direct start in that moment waits
        s.record("p1s")  # the same start, recorded by its task: not counted twice
        assert len([h for h in s._history if h[1] == "p1s"]) == 1
        clock.advance(600)
        assert s.check("core") is None
        clock.advance(200)
        s.decide("core", clock())
        clock.advance(START_GRACE_S + 1)
        s.record("core")  # sent long after it was decided: still the same start, counted once (quality L1)
        assert len([h for h in s._history if h[1] == "core"]) == 1


# --- quality re-check 2026-12-09: M2 (one round per Attention page), N1 (a start that never went) ----
def test_attention_reads_the_circuits_once_for_all_held_printers(tmp_path):
    import dataclasses
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.i18n import Msg
    from app.web.app import create_app
    from tests.conftest import CORE, FAST, P1S, Services
    printers = [dataclasses.replace(CORE, id=f"c{i}", name=f"CORE {i}") for i in range(5)] + [P1S]
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager(printers, factory, backoff=FAST, watchdog_interval_s=0.05)
    for p in printers:
        factory.controls[p.id].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files"), audit=svc.auth.audit)
    c = TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs))
    with c:
        login(c)
        jobs.requests.hold_for = lambda pid: Msg("hold.started_other")  # every printer held: Force start offered
        circuits = Circuits(svc.db, feature_on=lambda: True)
        circuits.save_circuit(None, name="Bench", fuse_a=10, limit_pct=10, racks=["A"], user="t")
        jobs.scheduler.circuits = circuits
        jobs.scheduler.rack_of = lambda pid: "A"
        rounds = []
        real = jobs.scheduler.round
        jobs.scheduler.round = lambda: rounds.append(1) or real()
        page = c.get("/attention").text
        assert page.count("Power circuit Bench is full") == 6
        assert len(rounds) == 1  # one read for six held printers, not one each


async def test_a_queue_start_that_never_went_does_not_count(clock, tmp_path):
    """Quality re-check N1: the queue decided a start, but request_start stopped before anything was sent (here:
    the printer reports an error by then). The decision is taken back; a start that was sent is kept."""
    async with Env(clock, tmp_path) as e:
        e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=60)
        jid = await e.uploaded_job("core")
        real = e.svc.request_start

        async def blocked(job_id, user, *, plate_confirmed):
            raise J.JobError(Msg("job.block.feeder"))
        e.svc.request_start = blocked
        e.svc.queue(jid, "ola")
        assert await e.svc.schedule_tick() == 1  # decided: counted at once
        await wait_until(lambda: not e.svc._tasks, msg="the task ended")
        assert [h for h in e.svc.scheduler._history if h[1] == "core"] == []  # nothing was sent: not counted
        assert e.svc.scheduler._pending == {}
        e.svc.request_start = real
        jid2 = await e.uploaded_job("p1s")
        await e.svc.start_or_queue(jid2, "ola", plate_confirmed=True)
        await wait_until(lambda: e.state(jid2) == J.START_OBSERVED, msg="started: the batch was free")
        assert len([h for h in e.svc.scheduler._history if h[1] == "p1s"]) == 1  # sent: kept, once
