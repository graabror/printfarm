"""Findings from the design review of 1.0.11 (2026-12-08), fixed after the operator's OK."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
I18N = {lang: json.loads((ROOT / "app/web/i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "nb", "uk")}


def _words(v: str) -> str:
    return re.sub(r"\{[^}]*\}", "", v)  # placeholders are not text


def test_norwegian_says_skriver_not_printer():
    """H2: the glossary says «skriver/skrivertype», never «printer»."""
    bad = [k for k, v in I18N["nb"].items() if re.search(r"\b[Pp]rinter", _words(v))]
    assert not bad, bad


def test_norwegian_verdict_is_godtatt_and_file_approval_is_godkjent():
    """H1: «Godtatt» for the verdict on a plate, «Godkjent» only for approving a file (operator 2026-12-08)."""
    nb = I18N["nb"]
    for k in ("project.verdict.accepted", "project.tile.accepted", "project.plates.f.accepted"):
        assert nb[k] == "Godtatt", k
    for k in ("project.files.st.approved", "project.cov.st.approved"):
        assert nb[k] == "Godkjent", k
    verdicts = [k for k in nb if I18N["en"].get(k, "").find("Accepted") >= 0]
    assert verdicts and not [k for k in verdicts if "Godkjent" in nb[k] or "godkjent" in nb[k]]


def test_the_door_uses_the_words_for_clearing():
    """M1: the door clears the plate in the same words as the tap («rydd/ryddet», «прибрати»)."""
    for k in ("tile.door_cleared", "door.undone", "rules.door_title", "job.ev.door_cleared"):
        assert "rydd" in I18N["nb"][k].lower() and "tøm" not in I18N["nb"][k].lower(), k
        assert "прибра" in I18N["uk"][k].lower() and "звільн" not in I18N["uk"][k].lower(), k
    assert "Tilsyn" in I18N["nb"]["door.undo_late"]


def test_out_of_date_and_no_ready_repeated():
    """M9: «out of date / utdatert», and a reason after «ready, but cannot start» does not say «Ready» again."""
    assert I18N["en"]["job.block.stale"] == "The status is out of date."
    assert I18N["nb"]["job.block.stale"] == "Statusen er utdatert."
    for lang, word in (("en", "Ready"), ("nb", "Klar"), ("uk", "Готов")):
        for k in ("project.st.all_done", "project.st.no_file", "project.st.no_part"):
            assert not I18N[lang][k].startswith(word), (lang, k)


def _web(tmp_path):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, Services
    from tests.test_web_jobs import PRUSA

    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user("ola", "operatør-passord-1", "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    Features(svc.db).set("projects", True, "admin")
    return TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)), jobs


def test_project_pages_keep_the_tab_open_drafts_on_parts_and_warn_of_an_empty_pool(tmp_path):
    """M5, M8 and H3."""
    from tests.conftest import csrf_of, login
    c, jobs = _web(tmp_path)
    with c:
        login(c, "ola", "operatør-passord-1")
        tok = csrf_of(c.get("/projects").text)
        r = c.post("/projects/new", data={"csrf": tok, "name": "Brackets", "priority": "high"}, follow_redirects=False)
        pid = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/projects/{pid}").text  # a draft opens on Parts and files
        assert 'href="/projects/%d?tab=parts" aria-current="page"' % pid in page
        assert 'name="tab" value="parts"' in page
        # A failing reservation sent from the Printers tab comes back to it (the app sends no Referer).
        r = c.post(f"/projects/{pid}/printers", data={"csrf": tok, "tab": "printers", "sel": "rack|nope"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("?tab=printers")
        printers = c.get(f"/projects/{pid}?tab=printers").text
        assert "the pool is empty" in printers and 'href="/projects#ppool"' in printers
        css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
        assert ".proj-appr td[data-label]::before" in css


def test_durations_in_pages_are_translated_and_never_start_with_zero_hours():
    """M6: no hard-coded "h"/"min" in the templates."""
    for p in (ROOT / "app/web/templates").glob("*.html"):
        src = p.read_text(encoding="utf-8")
        assert not re.search(r"// 3600 \}\} [ht] ", src), p.name


WALL = (ROOT / "app/web/static/js/wall.js").read_text(encoding="utf-8")
COMMON = (ROOT / "app/web/static/js/common.js").read_text(encoding="utf-8")
CSS = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")


def test_wall_and_files_accessibility_and_drop():
    """M2 focus ring on a label button, M3 the printer's name in the card buttons, M7 bigger band text on the
    wall, M10 a file dropped anywhere on the archive opens the upload, and no drag text on a touch screen."""
    assert "label.btn:has(input:focus-visible)" in CSS
    assert "aria-label=\"' + esc(text + \": \" + p.name)" in WALL
    assert "body[data-wall] .pb-row { font-size: var(--fs-m); }" in CSS
    assert "dialog[data-page-drop]" in COMMON and "showModal" in COMMON
    assert "data-page-drop" in (ROOT / "app/web/templates/files.html").read_text(encoding="utf-8")
    assert "(hover: none) and (pointer: coarse) { .drop-hint { display: none; } }" in CSS


def test_forecast_says_why_it_cannot_be_said(tmp_path):
    """M4: "cannot be said" comes with its reason: no printer, or a part without an approved file."""
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    pid = ps.create("Brackets", user="ola")
    part = ps.add_part(pid, "Bracket right", 4, "ola")
    ps.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (pid,))
    fc = ps.forecast(pid)
    assert fc["earliest"] is None and fc["why"] == "no_printers"
    ps.allocate(pid, "printer", "core", "ola")
    fc = ps.forecast(pid)
    assert fc["why"] == "no_file" and fc["why_part"] == "Bracket right"
    assert part


def test_low_findings_in_texts_and_templates():
    """L1, L2, L4, L5, L6, L7, L11, L12."""
    project = (ROOT / "app/web/templates/project.html").read_text(encoding="utf-8")
    alloc = (ROOT / "app/web/templates/_project_alloc.html").read_text(encoding="utf-8")
    assert "(p.state == 'draft' and p.activated_at) %}{{ state_btn('cancel'" in project  # L1
    assert "project.plates.f_help" in project  # L2
    assert "project.copy.help" in project and "project.copy.submit" in project  # L4
    assert "not in taken" in alloc and "t('project.scope.row') ~ ' ' ~ x.name" in alloc  # L5
    assert I18N["en"]["project.alloc.printers"] == "{n} printers"
    assert "by themselves" not in I18N["en"]["project.ov.rejected_help"]  # L6
    for lang in I18N:
        assert "/" not in I18N[lang]["project.badge"]  # L7
    assert "pad2(d.getDate())" in WALL and "fullDate(p.seen_ts)) + \")</span>\"" in WALL  # L11
    assert "input[type=checkbox], input[type=radio] { width: 24px; height: 24px; }" in CSS  # L12


def test_printer_types_are_counted_and_sorted_and_attention_lines_link(tmp_path):
    """L3, L8, L9 and L13."""
    from tests.conftest import csrf_of, login
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    pid = ps.create("Brackets", user="ola")
    part = ps.add_part(pid, "Bracket", 4, "ola")
    ps.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (pid,))
    ps.allocate(pid, "printer", "core", "ola")
    with c:
        import time
        end = time.time() + 3
        while not ps.attention_items() and time.time() < end:  # the printer's type comes with its first status
            time.sleep(0.05)
        items = ps.attention_items()
        assert items and items[0][1] == f"/projects/{pid}?tab=parts#part-{part}"
        login(c, "ola", "operatør-passord-1")
        page = c.get("/attention").text
        assert f'href="/projects/{pid}?tab=parts#part-{part}"' in page
    app_src = (ROOT / "app/web/app.py").read_text(encoding="utf-8")
    assert "total=len(tiles),  # the same number as the badge" in app_src
    web = (ROOT / "app/web/projects_web.py").read_text(encoding="utf-8")
    assert "flash.project_approved_unused" in web
    src = (ROOT / "app/domain/projects.py").read_text(encoding="utf-8")
    assert 're.split(r"(\\d+)", str(n))' in src
