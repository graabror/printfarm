"""The slicer as part of a release (docs/operations/ghcr.md, "The slicer image"): its own version and fingerprint,
the release check, the contract between the app and the slicing service in the tree, and the profiles the app
picks for every printer type it supports, without a real OrcaSlicer.

The profile names are OrcaSlicer's own (tests/fixtures/orca-profile-names.json, written by
tests/fixtures/make_orca_names.py from the version in slicer.lock).
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import stat
import sys
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.domain import quality as Q
from app.domain.archive import Archive
from app.domain.slicing import (MATERIALS, SLICER_FEATURES, SLICER_MIN, SliceService, SlicerClient,
                                SlicerConfig, missing_features, pick_filament, pick_printer, pick_process,
                                slicer_model)
from app.models import PROFILES, READ_ONLY
from tests.test_projects import _stl
from tests.test_slicer_service import _profiles
from tests.test_slicing_app import FAKE_COPY
from tests.fakes import files

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "slicer"))
import printfarm_slicer  # noqa: E402
from printfarm_slicer.server import create_app as slicer_app  # noqa: E402

anyio = pytest.mark.anyio


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sv = _load("slicer_version", ROOT / "scripts" / "slicer_version.py")
release_check = _load("release_check_slicer", ROOT / "scripts" / "release_check.py")


# --- the version and the fingerprint ------------------------------------------------------------------------
def _copy(tmp_path: Path) -> Path:
    """The slicer's inputs, its version file and the compose files, in a folder of their own."""
    root = tmp_path / "repo"
    for item in (*sv.INPUTS, sv.VERSION_FILE, *sv.COMPOSE):
        src, dst = ROOT / item, root / item
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        elif src.is_file():
            shutil.copy2(src, dst)
    return root


def test_the_tree_fits_its_slicer_version():
    ok, msg = sv.check(ROOT)
    assert ok, msg
    assert release_check.check_slicer() == (True, msg)
    assert printfarm_slicer.__version__ == sv.read(ROOT)["version"]


def test_a_changed_slicer_without_a_new_version_stops_a_release(tmp_path, monkeypatch):
    root = _copy(tmp_path)
    assert sv.check(root)[0]
    f = root / "slicer" / "printfarm_slicer" / "orca.py"
    f.write_text(f.read_text() + "\n# a change\n")
    ok, msg = sv.check(root)
    assert not ok and "without a new version" in msg and "slicer_version.py bump" in msg
    monkeypatch.setattr(release_check, "ROOT", root)
    assert release_check.check_slicer() == (False, msg)
    # Line endings from a Windows checkout and Python's caches change nothing.
    (root / "slicer" / "printfarm_slicer" / "__pycache__").mkdir(exist_ok=True)
    (root / "slicer" / "printfarm_slicer" / "__pycache__" / "x.pyc").write_bytes(b"x")
    old = sv.read(root)["version"]
    major, minor, patch = (int(x) for x in old.split(".")[:3])
    new = f"{major}.{minor}.{patch + 1}"
    with pytest.raises(SystemExit, match="older"):
        sv.bump(f"{major}.{minor}.{max(patch - 1, 0)}" if patch else "0.0.1", root)
    sv.bump(new, root)
    assert sv.check(root) == (True, f"version {new}, unchanged since it was set")
    epoch = sv.read(root)["epoch"]
    import time as _t
    monkeypatch.setattr(sv.time, "time", lambda: _t.time() + 3600)
    sv.bump(new, root)  # the same version again keeps its time, so it is the same image (review N3)
    assert sv.read(root)["epoch"] == epoch
    for c in sv.COMPOSE:  # the compose files name the new version
        assert f"printfarm-slicer:{new}" in (root / c).read_text()
    assert f'__version__ = "{new}"' in (root / sv.INIT).read_text()
    crlf = root / "packaging" / "docker" / "slicer-requirements.txt"
    crlf.write_bytes(crlf.read_bytes().replace(b"\n", b"\r\n"))
    assert sv.check(root)[0]


def test_a_compose_file_with_another_slicer_tag_is_caught(tmp_path):
    root = _copy(tmp_path)
    c = root / "packaging" / "docker" / "compose.ghcr.yaml"
    c.write_text(c.read_text().replace(f"printfarm-slicer:{sv.read(root)['version']}", "printfarm-slicer:latest"))
    ok, msg = sv.check(root)
    assert not ok and "compose.ghcr.yaml names the slicer image latest" in msg


def test_a_broken_version_file_is_caught(tmp_path):
    root = _copy(tmp_path)
    (root / sv.VERSION_FILE).write_text("{")
    ok, msg = sv.check(root)
    assert not ok and "missing or broken" in msg


# --- the app and the slicing service in the tree -------------------------------------------------------------
def test_the_slicer_in_the_tree_has_what_the_app_needs():
    """One place says which slicer the app needs (SLICER_MIN, quoted by the changelog and docs/features/slicing.md);
    the slicer in the tree is at least that, and reports every feature the app uses."""
    def v(x):
        return tuple(int(p) for p in x.split("."))
    assert v(printfarm_slicer.__version__) >= v(SLICER_MIN)
    assert set(SLICER_FEATURES) <= set(printfarm_slicer.FEATURES)
    assert missing_features({"features": list(printfarm_slicer.FEATURES)}) == []
    assert missing_features({"service": "0.1.0"}) == list(SLICER_FEATURES)  # a slicer from before 1.0.12
    assert f"slicing service {SLICER_MIN}" in (ROOT / "docs" / "features" / "slicing.md").read_text(encoding="utf-8")


@anyio
async def test_the_app_and_the_slicer_in_the_tree_slice_every_feature(tmp_path):
    """A chosen profile carried over (process_from), print quality with its additions, and Adjust: each one
    slices through the slicer in the tree, and none ends in slicer_too_old."""
    roots = _profiles(tmp_path)
    result = files.bambu_3mf(tmp_path / "done.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_COPY.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["FAKE_RESULT"] = str(result)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    sapp = slicer_app(binary=fake, profile_roots=[roots], key="k", vendors=["BBL"], user_profiles=tmp_path / "own")
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    async with sapp.router.lifespan_context(sapp):
        client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
        assert missing_features(await client.health()) == []
        svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
        src = archive.add(_stl(tmp_path / "cube.stl"), "cube.stl", "ola")
        asks = {"process_from": {"process_from": "0.20mm Standard @BBL A1"},
                "quality": {"intent": "strong"},
                "adjust": {"intent": "fast", "adjust": {"wall_loops": 3, "brim": 1}}}
        for what, kw in asks.items():
            jid = svc.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola", reuse=False, **kw)
            for _ in range(60):
                await svc.tick()
                if svc.get(jid)["state"] in ("done", "failed"):
                    break
                await asyncio.sleep(0.05)
            job = svc.get(jid)
            assert job["state"] == "done", (what, job)
            info = json.loads(archive.get(job["result_id"])["slice_info"])
            if what == "process_from":
                assert info["process_from"] == "0.20mm Standard @BBL A1"
            else:
                assert "adjusted" in info and job["adjust_sent"], (what, info)


# --- the profiles for every supported printer type, without OrcaSlicer ----------------------------------------
FIX = json.loads((ROOT / "tests" / "fixtures" / "orca-profile-names.json").read_text(encoding="utf-8"))
SUPPORTED = [p for p in PROFILES if p.support != READ_ONLY]
# Supported models OrcaSlicer (the version in slicer.lock) has no printer profile for: slicing them says "no printer
# profile". A new OrcaSlicer that adds one makes this list wrong, and the test says so.
# H2C (supported since 2026-12-11): the app does not slice for it; a file sliced with the Bambu Studio command line
# laid its purge line and no more (2026-12-11), so H2C files come sliced from Bambu Studio. H2D, H2D Pro and X2D
# (supported like the H2C since 2026-12-22) have two extruders too, and their files come from Bambu Studio as well.
NO_SLICER_PROFILE = {"MK3.9", "MK3.9S", "HT90", "HT90 HT", "H2C", "H2D", "H2D Pro", "X2D"}
# Types with a printer profile but no process profile of their own: slicing says "no process profile" instead of
# using another model's (before 1.0.12 the app took any "0.20mm" profile, of any maker).
NO_PROCESS = {"MK4|0.6", "MK4|0.8", "MK3.5|0.8"}


def _names(key: str, kind: str):
    return [FIX["names"][i] for i in FIX["types"][key][kind]]


def test_every_supported_model_has_a_printer_profile_or_is_known_not_to():
    have = {k.split("|")[0] for k in FIX["types"]}
    assert {p.model for p in SUPPORTED} - have == NO_SLICER_PROFILE
    for key, t in FIX["types"].items():
        model, nz = key.split("|")
        assert t["printer"].endswith(f" {nz} nozzle") and slicer_model(model) in t["printer"], key


def _belongs(name: str, vendor: str, model: str, nozzle: float, kind: str) -> bool:
    """A process profile must be made for the model and nozzle (Prusa's name no compatible printers, so the service
    lists them all); a filament profile is listed by the service only for printers it names, so it must only be
    of the right maker."""
    n = Q.norm(name).lower()
    if kind == "process":
        return name in Q.own_processes([name], model, nozzle) and ("@bbl" in n) == (vendor == "bambu")
    return ("@bbl" in n) == (vendor == "bambu")


@pytest.mark.parametrize("key", sorted(FIX["types"]))
def test_the_default_profiles_belong_to_the_type(key):
    """What Settings › Slicing shows as each type's defaults and what a slice job uses when nothing is chosen: the
    process for every print quality and the filament for every material are the type's own (in 1.0.11 a Bambu with
    a 0.6 nozzle got a Prusa MK3S process, and a CORE One L had no filament but PLA)."""
    model, nz = key.split("|")
    nozzle, vendor = float(nz), FIX["types"][key]["vendor"]
    procs, fils = _names(key, "process"), _names(key, "filament")
    default = pick_process(procs, model, nozzle)
    if key in NO_PROCESS:
        assert default is None and all(Q.resolve(procs, model, nozzle, i).profile is None for i in Q.INTENTS)
        return
    assert default and _belongs(default, vendor, model, nozzle, "process"), (key, default)
    for intent in Q.INTENTS:
        p = Q.resolve(procs, model, nozzle, intent).profile
        assert p in procs and _belongs(p, vendor, model, nozzle, "process"), (key, intent, p)
    for mat in MATERIALS:
        f = pick_filament(fils, vendor, mat, model, nozzle)
        if f is None:
            continue  # the maker has no profile for this material: the slice job says so
        assert f in fils and mat in f.upper() and _belongs(f, vendor, model, nozzle, "filament"), (key, mat, f)


def test_the_common_materials_have_a_filament_profile_on_every_type():
    """PLA and PETG slice on every type the app can slice for (the CORE One L borrows the CORE One's)."""
    gaps = [(key, mat) for key in FIX["types"] for mat in ("PLA", "PETG")
            if pick_filament(_names(key, "filament"), FIX["types"][key]["vendor"], mat, key.split("|")[0],
                             float(key.split("|")[1])) is None]
    assert gaps == []


def test_the_fixture_has_the_names_the_printer_is_picked_by():
    machines = sorted({t["printer"] for t in FIX["types"].values()})
    for key, t in FIX["types"].items():
        model, nz = key.split("|")
        assert pick_printer(machines, t["vendor"], model, float(nz)) == t["printer"], key


@pytest.mark.parametrize("features,warned", [([], True), (list(printfarm_slicer.FEATURES), False)])
def test_settings_says_when_the_slicer_is_older_than_the_app_needs(tmp_path, features, warned):
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, login

    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    health = {"ok": True, "service": "0.1.0" if not features else SLICER_MIN, "slicer": "OrcaSlicer 2.5.2",
              "binary": "orca-slicer", "profiles": 3, "queued": 0, **({"features": features} if features else {})}

    def handler(request):
        if request.url.path == "/health":
            return httpx.Response(200, json=health)
        return httpx.Response(200, json={"names": [], "user": []})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client)) as c:
        login(c)
        page = c.get("/admin/slicer").text
        assert ("older than this printfarm needs (slicer 1.0.12 or newer)" in page) == warned
        # The warning says what still works and links to the steps in Help (quality review M1, N1).
        assert ('Strong, Fast and Adjust fail' in page and 'href="/help#files-that-do-not-fit"' in page) == warned
        assert 'id="files-that-do-not-fit"' in c.get("/help").text


# --- the fingerprint follows Git (quality review L1) -----------------------------------------------------------
def test_the_fingerprint_counts_only_what_git_tracks_and_a_clean_tree_is_the_same_without_git(tmp_path):
    import subprocess
    root = _copy(tmp_path)
    walked = sv.fingerprint(root)  # not a Git checkout: the folders, without caches and build output
    git = ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    assert sv._tracked(root) is not None and sv.fingerprint(root) == walked
    # Untracked and ignored files never count, in Git; outside Git the usual ones are left out too.
    for junk in ("slicer/printfarm_slicer.egg-info/PKG-INFO", "slicer/.mypy_cache/a", "slicer/notes.txt"):
        (root / junk).parent.mkdir(parents=True, exist_ok=True)
        (root / junk).write_text("x")
    assert sv.fingerprint(root) == walked and sv.check(root)[0]
    (root / "slicer" / "notes.txt").unlink()
    shutil.rmtree(root / ".git")
    assert sv.fingerprint(root) == walked
    # A tracked file that changes does count.
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    f = root / "slicer" / "printfarm_slicer" / "jobs.py"
    f.write_text(f.read_text() + "# x\n")
    assert sv.fingerprint(root) != walked


# --- publishing never overwrites a slicer version (quality review L2) -----------------------------------------
FAKE_CRANE = r"""#!/bin/sh
# A fake crane: answers from $CRANE_STATE (JSON: {"configs": {ref: config}, "tags": {repo: [tags]}}).
exec "$PYTHON" - "$@" <<'PY'
import json, os, sys
state = json.load(open(os.environ["CRANE_STATE"]))
cmd, arg = sys.argv[1], sys.argv[2]
if cmd == "digest":
    if arg in state["configs"]:
        print("sha256:" + "0" * 64); sys.exit(0)  # one digest for every tag that is there
    print("MANIFEST_UNKNOWN: manifest unknown", file=sys.stderr); sys.exit(1)
if cmd == "config":
    sys.stdout.write(state["configs"][arg]); sys.exit(0)
if cmd == "ls":
    print("\n".join(state["tags"].get(arg, []))); sys.exit(0)
sys.exit(2)
PY
"""


def _oci(path: Path, config: str) -> Path:
    import hashlib
    import io
    import tarfile
    cfg = config.encode()
    manifest = json.dumps({"config": {"digest": "sha256:" + hashlib.sha256(cfg).hexdigest()}}).encode()
    mdig = hashlib.sha256(manifest).hexdigest()
    with tarfile.open(path, "w") as t:
        for name, data in (("index.json", json.dumps({"manifests": [{"digest": "sha256:" + mdig}]}).encode()),
                           (f"blobs/sha256/{mdig}", manifest)):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    return path


def test_publishing_never_overwrites_a_slicer_version_and_moves_latest_only_forward(tmp_path, monkeypatch):
    pub = _load("publish_ghcr_l2", ROOT / "scripts" / "publish_ghcr.py")
    v = pub.slicer_version()
    crane = tmp_path / "crane"
    crane.write_text(FAKE_CRANE)
    crane.chmod(0o755)
    state = tmp_path / "state.json"
    monkeypatch.setenv("CRANE_STATE", str(state))
    monkeypatch.setenv("PYTHON", sys.executable)
    reg = pub.Registry(crane)
    folder = tmp_path / "printfarm-docker-1.0.12"
    folder.mkdir()
    for arch in ("amd64", "arm64"):
        _oci(folder / f"printfarm-slicer-ghcr-{v}-{arch}.tar", f'{{"arch": "{arch}"}}')
    pins = {a: pub.local_config_digest(folder / f"printfarm-slicer-ghcr-{v}-{a}.tar") for a in ("amd64", "arm64")}
    monkeypatch.setattr(pub, "_slicer_pins", lambda: pins)  # the built images are the pinned ones
    repo = "ghcr.io/eier/printfarm-slicer"

    def run(configs, tags):
        state.write_text(json.dumps({"configs": configs, "tags": {repo: tags}}))
        return pub.plan(folder, "eier", latest=True, registry=reg)

    # Not there yet: pushed, and latest moves, past an older version (1.0.2.4 was the last with the app's tag).
    cmds = run({}, ["1.0.2.4", "latest"])
    assert ["tag", f"{repo}:{v}", "latest"] in cmds and sum(c[0] == "push" for c in cmds) == 2
    # The same image already there, fully: nothing to do.
    same = {f"{repo}:{v}-amd64": '{"arch": "amd64"}', f"{repo}:{v}-arm64": '{"arch": "arm64"}'}
    done = {**same, f"{repo}:{v}": "{}", f"{repo}:latest": "{}"}
    assert run(done, [v, "latest"]) == []
    # A run that stopped after the architecture tags: the shared tag compose.yaml names, and latest, are written
    # now, without pushing the images again (quality review L2, 2026-12-09).
    cmds = run(same, [f"{v}-amd64", f"{v}-arm64"])
    assert [c[0] for c in cmds] == ["index", "tag"] and cmds[0][3] == f"{repo}:{v}"
    # One that stopped between the architectures: the missing one is pushed, then the shared tag and latest
    # (quality review L4); an existing one with another image is still refused.
    cmds = run({f"{repo}:{v}-amd64": '{"arch": "amd64"}'}, [f"{v}-amd64"])
    assert [c[0] for c in cmds] == ["push", "index", "tag"] and cmds[0][2] == f"{repo}:{v}-arm64"
    with pytest.raises(SystemExit, match="amd64.*never overwritten"):
        run({f"{repo}:{v}-amd64": '{"arch": "other"}'}, [f"{v}-amd64"])
    # One that stopped before latest: only latest.
    assert run({**same, f"{repo}:{v}": "{}"}, [v]) == [["tag", f"{repo}:{v}", "latest"]]
    # Another image under the same version: refused, with what to do.
    with pytest.raises(SystemExit, match="never overwritten.*slicer_version.py bump"):
        run({**same, f"{repo}:{v}-arm64": '{"arch": "other"}'}, [v])
    # A newer version on ghcr.io already: this one is pushed, latest stays.
    cmds = run({}, ["99.0.0", "latest"])
    assert cmds and not any(c[0] == "tag" for c in cmds)
    # The release's question, with the same fake crane.
    state.write_text(json.dumps({"configs": {f"{repo}:{v}": "{}"}, "tags": {}}))
    assert pub.slicer_published("eier", reg) == 0
    state.write_text(json.dumps({"configs": {}, "tags": {}}))
    assert pub.slicer_published("eier", reg) == 1
    assert pub.slicer_published("eier", pub.Registry(tmp_path / "no-crane")) == 2


def test_the_offline_steps_in_docker_md_name_the_image_compose_asks_for():
    """docker.md's steps without internet must give exactly compose.yaml's slicer image: every image name and
    docker tag there is that name (a farm that loaded the build's file got another name and waited on ghcr.io,
    2026-12-09)."""
    import re
    compose = (ROOT / "packaging" / "docker" / "compose.yaml").read_text(encoding="utf-8")
    want = re.search(r"image: (ghcr\.io/\S+/printfarm-slicer):(\S+)", compose)
    doc = (ROOT / "docs" / "operations" / "docker.md").read_text(encoding="utf-8")
    named = re.findall(r"(ghcr\.io/[\w.-]+/printfarm-slicer):([\w.<>-]+)", doc)
    assert named and {n for n, _t in named} == {want.group(1)}
    assert {t for _n, t in named} <= {want.group(2), "<version>"}
    # The slicer is only on ghcr.io (operator 2026-12-08): the release download has no slicer file, so the ways
    # without internet never send a farm to one (quality review M2, 2026-12-09).
    ways = doc.split("**Without internet:**")[1:]
    assert len(ways) == 2
    help_text = (ROOT / "app" / "web" / "help" / "user-guide.md").read_text(encoding="utf-8")
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    # The release that moved the slicer to ghcr.io only (1.0.13) says so; later sections need not repeat it.
    newest = next(s for s in log.split("\n## ")[1:] if s.startswith("1.0.13 "))
    for text in [w.split("\n\n")[0] for w in ways] + [help_text, newest]:
        assert "printfarm-slicer-ghcr-" not in text and "release folder" not in text
    # The pull names the farm's architecture: an arm64 Mac would otherwise save an arm64 image for an amd64 farm
    # (quality review L5).
    for text in [w.split("\n\n")[0] for w in ways] + [help_text, newest]:
        pulls = re.findall(r"docker pull[^`]*", text)
        assert pulls and all("--platform linux/amd64" in p for p in pulls) and "linux/arm64" in text
    # Pull and save, load, check the name, and only then the AppImage.
    for w in ways:
        order = [w.index(x) for x in ("docker pull", "docker save", "docker load", "docker image ls", "AppImage")]
        assert order == sorted(order)



def test_the_slicer_is_pinned_by_its_image_id_before_the_release(tmp_path, monkeypatch):
    """Kvalitet L4 and the main thread: slicer_version.py pin locks each architecture's image ID from a local,
    reproducible build (here a build folder already made); bump keeps it for the same version and content and drops
    it for a new one; release_check reminds on dev and fails at release time when the version changed."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import slicer_version as sv
    vf = tmp_path / sv.VERSION_FILE
    vf.parent.mkdir(parents=True)
    vf.write_text(json.dumps({"version": "1.0.13", "fingerprint": "f", "epoch": 1}))
    assert not sv.pinned(tmp_path)[0] and "slicer_version.py pin" in sv.pinned(tmp_path)[1]
    build = tmp_path / "dist" / "printfarm-docker-x"
    build.mkdir(parents=True)
    for a in ("amd64", "arm64"):
        _oci(build / f"printfarm-slicer-ghcr-1.0.13-{a}.tar", f'{{"architecture": "{a}"}}')
    images = sv.built_images(tmp_path / "dist", "1.0.13")
    assert images["amd64"] != images["arm64"] and all(v.startswith("sha256:") for v in images.values())
    sv.pin(images, tmp_path)
    data = json.loads(vf.read_text())
    assert sv.pinned(tmp_path)[0] and data["images"] == images and data["fingerprint"] == "f"
    with pytest.raises(SystemExit):
        sv.pin({"amd64": "sha256:x", "arm64": images["arm64"]}, tmp_path)
    with pytest.raises(SystemExit, match="no printfarm-slicer-ghcr-9.9.9-amd64.tar"):
        sv.built_images(tmp_path / "dist", "9.9.9")
    import release_check
    monkeypatch.setattr(sv, "pinned", lambda root: (False, "no image ID"))
    monkeypatch.setattr(sv, "read", lambda root=None: {"version": "1.0.14"})
    monkeypatch.setattr(release_check, "git", lambda *a: json.dumps({"version": "1.0.13"}))
    assert release_check.check_slicer_pinned(False)[0] and "reminder" in release_check.check_slicer_pinned(False)[1]
    assert not release_check.check_slicer_pinned(True)[0]
    monkeypatch.setattr(release_check, "git", lambda *a: json.dumps({"version": "1.0.14"}))
    assert release_check.check_slicer_pinned(True)[0]  # the version on main: a reminder only



def test_a_new_slicer_version_must_be_released_with_the_same_version(monkeypatch):
    """Kvalitet L1: slicer <v> is found at tag v<v> (the Docker line reads its pin there), so at release time a
    slicer version that changed since main must equal the version being released."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import release_check
    import slicer_version as sv
    monkeypatch.setattr(sv, "read", lambda root=None: {"version": "1.0.14"})
    monkeypatch.setattr(release_check, "git", lambda *a: json.dumps({"version": "1.0.13"}))
    monkeypatch.setattr(sv, "pinned", lambda root: (True, "pinned"))
    monkeypatch.setattr(release_check, "version", lambda: "1.0.15")
    ok, msg = release_check.check_slicer_pinned(True)
    assert not ok and "must equal the version it is released with" in msg
    assert release_check.check_slicer_pinned(False)[0]  # on dev: not a failure
    monkeypatch.setattr(release_check, "version", lambda: "1.0.14")
    assert release_check.check_slicer_pinned(True)[0]
