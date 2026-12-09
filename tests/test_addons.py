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
    assert docker["online"] == ["wget -O printfarm-installer.sh https://github.com/graabror/printfarm/releases/latest/"
                                "download/printfarm-installer.sh && sudo sh printfarm-installer.sh --add slicing"]
    assert docker["offline_line"] == "sudo sh /media/*/*/printfarm-installer.sh --add slicing"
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
        assert "/media/*/*/printfarm-installer.sh --add slicing" in page
        assert "first set up before 1.0.13" in page and "Selected: press Ctrl+C" in page
        assert '<a href="/admin/addons" aria-current="page">Add-ons</a>' in page
        main = page[page.index('class="settings-main"'):]
        assert 'method="post"' not in main  # nothing to press that runs anything: the person runs the line
