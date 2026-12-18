"""The menu marks the page a form's answer belongs to, not Status (quality review 2026-12-16)."""
from __future__ import annotations

import inspect
import re

import pytest

from app.web.page_of import _opens, page_of
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_web_jobs import web  # noqa: F401  (fixture)


def _marked(html):
    nav = html.split('<nav class="nav"')[1].split("</header>")[0]
    return re.findall(r'<a [^>]*?href="([^"]+)"[^>]*aria-current="page"', nav)


def test_the_answer_to_a_file_action_marks_files(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        jobs.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('ui.lang_switch', 'en,uk', '2026-12-16')")
        a = jobs.archive.add(files.bgcode(tmp / "a.bgcode"), "a.bgcode", "ola")
        page = c.get("/files").text
        assert _marked(page) == ["/files"]
        jobs.archive.delete(a, "ola")  # gone meanwhile: the answer is a message on the page
        r = c.post("/files/bulk", data={"csrf": csrf_of(page), "ids": [str(a)], "action": "delete"})
        assert r.status_code == 200 and _marked(r.text) == ["/files"]
        assert 'href="/lang/uk?next=/files"' in r.text
        assert c.get("/files").status_code == 200


@pytest.mark.parametrize("sent,page", [
    ("/files/bulk", "/files"), ("/files", "/files"), ("/files/12/slice", "/files/12"), ("/operations/5/confirm", "/operations/5"),
    ("/slice-jobs/3/manual", "/files"), ("/requests", "/files"), ("/jobs", "/jobs"), ("/attention/control", "/attention"),
    ("/admin/backup/create", "/admin/backup"), ("/admin/setup/import", "/admin/backup"), ("/admin/rows", "/admin/racks"),
    ("/admin/racks/4/move", "/admin/racks"), ("/admin/racks-colour", "/admin/racks"), ("/admin/update/check", "/admin/update"),
    ("/admin/printers/p1/accept-cert", "/admin/printers/p1/edit"),
    ("/admin/printers/p1", "/admin/printers/p1/edit"), ("/admin/printers/export", "/admin/printers"), ("/admin/printers", "/admin/printers"),
    ("/folders", "/files"), ("/folders/3/rename", "/files"), ("/folders/3/delete", "/files"), ("/admin/printers/import/check", "/admin/printers/import"),
    ("/settings/statistics/delete-older", "/settings/statistics"), ("/stock/count/preview", "/stock/count"),
    ("/firmware/approve", "/firmware"), ("/feedback/export", "/feedback"), ("/projects/7/state", "/projects/7"),
    ("/no/such/form", "/"), ("//elsewhere.example/x", "/"), ("/", "/"), ("", "/"),
])
def test_the_page_of_a_form(web, sent, page):  # noqa: F811
    assert page_of(web[3].app.routes, sent) == page


# Forms that answer with data, or only by going on to another page: no page of the app is shown at their address
NO_PAGE = ("/api/", "/internal/", "/print-host/", "/appearance/derive", "/logout", "/getting-started/hide")


def _forms(routes):
    return [(r, re.sub(r"\{[^}]+\}", "1", r.path)) for r in routes if "POST" in (getattr(r, "methods", None) or ())]


def test_every_form_has_a_page(web):  # noqa: F811
    """A new form is found too: its address stands under its page, or is listed in page_of.ELSEWHERE or NO_PAGE."""
    routes = web[3].app.routes
    forms = _forms(routes)
    assert len(forms) > 150
    assert [p for _, p in forms if page_of(routes, p) == "/" and not p.startswith(NO_PAGE)] == []


def _admin_only(route):
    """The first require() in the route: for administrators?"""
    m = re.search(r'require\(request(?:, *"(\w+)")?\)', inspect.getsource(route.endpoint))
    return bool(m) and m.group(1) == "admin"


def test_no_form_for_operators_leads_to_a_page_for_administrators(web):  # noqa: F811
    """Quality review 2026-12-16: the language switch after an error on a printer's settings ended in "Forbidden"."""
    routes = web[3].app.routes
    wrong = []
    for r, sent in _forms(routes):
        page = page_of(routes, sent)
        shown = next(x for x in routes if _opens(x, page))
        if _admin_only(shown) and not _admin_only(r):
            wrong.append(sent)
    assert wrong == ["/admin/printers/test"]  # answers with data, never with a page


def test_a_folder_name_in_use_marks_files(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        csrf = csrf_of(c.get("/files").text)
        for _ in range(2):
            r = c.post("/folders", data={"csrf": csrf, "name": "Lids"})
        assert r.status_code == 409 and _marked(r.text) == ["/files"]
