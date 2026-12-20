"""Settings › Add-ons and the lines per way of installing (app/web/addons_web.py, app/install_track.py,
docs/design/first-run-and-settings.md 2c)."""
from __future__ import annotations

from fastapi.testclient import TestClient

from app import install_track
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, login


def test_each_way_gets_its_own_line_and_the_simple_way_is_told_it_needs_docker():
    docker = install_track.add_slicing("docker")
    assert docker["online"] == ["wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/"
                                "download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh --add slicer"]
    assert docker["offline_line"] == "sudo sh /media/*/*/printfarm-install-linux.sh --add slicer"
    assert docker["online_note"] == "addons.before_1013"
    ghcr = install_track.add_slicing("ghcr")
    assert ghcr["online"][0].endswith("install-docker.sh | sh -s -- --add slicing")
    assert ghcr["online_win"][0] == '$env:PRINTFARM_ADD = "slicing"' and ghcr["online_win"][1].endswith("install-docker.ps1 | iex")
    assert install_track.add_slicing("deb") == {"needs_docker": True, "offline": "addons.offline.move"}
    assert install_track.add_slicing("dev") == {"dev": True}


def test_the_way_of_installing_is_read_from_the_machine_itself(tmp_path):
    """Quality review, H1: the printfarm image sets PRINTFARM_SUPERVISED=1 too, so a container must win."""
    dockerenv = tmp_path / ".dockerenv"
    none = tmp_path / "no-dockerenv"
    dockerenv.write_text("")
    assert install_track.track({"PRINTFARM_SUPERVISED": "1"}, dockerenv) == "docker"
    assert install_track.track({"PRINTFARM_SUPERVISED": "1", "PRINTFARM_UPDATE_MODE": "pull"}, dockerenv) == "ghcr"
    assert install_track.track({"PRINTFARM_SUPERVISED": "1"}, none) == "deb"
    assert install_track.track({}, none) == "dev"
    assert install_track.setup_code_lines("docker")[0]["label"] == "install.way.docker"


def test_a_slicer_that_answers_something_else_than_json_is_not_answering():
    """Quality review, L1: a proxy or another service on the slicer's address never gives a 500."""
    import asyncio
    import types
    from app.web import addons_web

    async def bad_json():
        raise ValueError("Expecting value: line 1 column 1 (char 0)")

    async def a_list():
        return ["not", "a", "dict"]

    for health in (bad_json, a_list):
        fake_jobs = types.SimpleNamespace(slicing=types.SimpleNamespace(enabled=True,
                                                                         client=types.SimpleNamespace(health=health)))
        assert asyncio.run(addons_web._slicer_state_for(fake_jobs)) == {"state": "down"}


def test_the_release_tag_follows_the_release_names():
    assert install_track.release_tag("1.0.13") == "v1.0.13"
    assert install_track.release_tag("1.0.13.5+gabc") == "v1.0.13"
    assert install_track.release_tag("0.4.0~beta.10.12+gabc") == "v0.4.0-beta.10"
    assert install_track.release_tag("1.0.13~dev.4+gabc") is None


def _client(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    return TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))


def test_the_page_shows_the_line_for_this_machine_and_never_installs(tmp_path, monkeypatch):
    c = _client(tmp_path)
    with c:
        login(c, "leser", VIEWER_PW)
        assert c.get("/admin/addons").status_code == 403
        c.cookies.clear()
        login(c)
        monkeypatch.setattr(install_track, "track", lambda *a, **k: "ghcr")
        page = c.get("/admin/addons").text
        assert "Not installed" in page and "install-docker.sh | sh -s -- --add slicing" in page
        assert "PRINTFARM_ADD" in page and 'data-copy="addSliceWin1"' in page
        assert "ghcr.io" in page and "lscr.io" in page  # what is fetched, and from where
        monkeypatch.setattr(install_track, "track", lambda *a, **k: "deb")
        page = c.get("/admin/addons").text
        assert "needs printfarm in Docker" in page and "--add slicing" not in page
        monkeypatch.setattr(install_track, "track", lambda *a, **k: "docker")
        page = c.get("/admin/addons").text
        assert "/media/*/*/printfarm-install-linux.sh --add slicer" in page
        assert "first set up before 1.0.13" in page and "Selected: press Ctrl+C" in page
        assert '<a href="/admin/addons" aria-current="page">Add-ons</a>' in page
        main = page[page.index('class="settings-main"'):]
        # nothing to press that runs anything: the person runs the line. The one form is the live view limit, a setting
        assert main.count('method="post"') == main.count('action="/admin/addons/camera-streams"') == 1


# --- the camera add-on: ffmpeg (docs/features/camera-addon.md) --------------------------------------------------

def _ffmpeg(path, body='echo "ffmpeg version n9.1-7-gb19b76de55 Copyright"'):
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)
    return path


def test_ffmpeg_is_the_chosen_file_then_the_add_on_then_the_path(tmp_path, monkeypatch):
    from app import ffmpeg
    monkeypatch.delenv("PRINTFARM_FFMPEG", raising=False)
    monkeypatch.setattr(ffmpeg, "ADDON", tmp_path / "addon")
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    assert ffmpeg.find() == "/usr/bin/ffmpeg"
    _ffmpeg(tmp_path / "addon")
    assert ffmpeg.find() == str(tmp_path / "addon")
    monkeypatch.setenv("PRINTFARM_FFMPEG", str(_ffmpeg(tmp_path / "mine")))
    assert ffmpeg.find() == str(tmp_path / "mine")
    # A wrong path is seen, not hidden by another ffmpeg
    monkeypatch.setenv("PRINTFARM_FFMPEG", str(tmp_path / "missing"))
    assert ffmpeg.find() is None


def test_the_add_ons_page_shows_the_camera_for_each_way(tmp_path, monkeypatch):
    from app import ffmpeg
    monkeypatch.delenv("PRINTFARM_FFMPEG", raising=False)
    monkeypatch.setattr(ffmpeg, "ADDON", tmp_path / "addon")
    monkeypatch.setattr(ffmpeg.shutil, "which", lambda name: None)
    c = _client(tmp_path)
    with c:
        login(c)
        for way, line in (("docker", "printfarm-install-linux.sh --add camera"), ("deb", "sudo apt install ffmpeg"),
                          ("ghcr", "has no line for it"), ("dev", "has no line for it")):
            monkeypatch.setattr(install_track, "track", lambda *a, w=way, **k: w)
            page = c.get("/admin/addons").text.split('id="camera"')[1]
            assert "Not installed" in page and line in page, way
        _ffmpeg(tmp_path / "addon")
        page = c.get("/admin/addons").text.split('id="camera"')[1]
        assert "Installed · ffmpeg n9.1-7-gb19b76de55" in page and "--add camera" not in page
        # There, but it does not run (another processor, or a wrong PRINTFARM_FFMPEG): said, with the path
        _ffmpeg(tmp_path / "addon", "exit 1")
        assert "does not run as ffmpeg" in c.get("/admin/addons").text
        monkeypatch.setenv("PRINTFARM_FFMPEG", "/no/such/file")
        assert "/no/such/file does not run as ffmpeg" in c.get("/admin/addons").text


def test_the_lock_names_a_build_for_each_processor():
    import json
    import re
    from pathlib import Path
    lock = json.loads((Path(__file__).parents[1] / "packaging" / "docker" / "ffmpeg.lock").read_text())
    assert lock["release"].startswith("https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-")
    # Only a month-end build stays on the release page
    import datetime
    y, m, d = map(int, re.search(r"autobuild-(\d+)-(\d+)-(\d+)-", lock["release"]).groups())
    assert (datetime.date(y, m, d) + datetime.timedelta(days=1)).day == 1
    for arch, word in (("amd64", "linux64-lgpl"), ("arm64", "linuxarm64-lgpl")):
        a = lock["archive"][arch]
        assert word in a["name"] and "gpl" in lock["licence"].lower() and a["size"] > 10_000_000
        assert all(re.fullmatch(r"[0-9a-f]{64}", a[k]) for k in ("sha256", "ffmpeg_sha256"))
