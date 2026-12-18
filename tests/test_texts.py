"""The app's words and page details: the glossary words in each language, decimal signs, durations, and small
template and style details from the design reviews and on-screen checks."""
from __future__ import annotations

import json
import re
from pathlib import Path

from tests.conftest import login
from tests.test_web_jobs import upload, web  # noqa: F401  (fixture)


# --- from test_design_review_1011.py: Findings from the design review of 1.0.11 (2026-12-08), fixed after the operator's OK.
ROOT = Path(__file__).resolve().parents[1]


I18N = {lang: json.loads((ROOT / "app/web/i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "uk")}


def _words(v: str) -> str:
    return re.sub(r"\{[^}]*\}", "", v)  # placeholders are not text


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


def test_the_door_uses_the_words_for_clearing():
    """M1: the door clears the plate in the same words as the tap («прибрати»)."""
    for k in ("tile.door_cleared", "door.undone", "rules.door_title", "job.ev.door_cleared"):
        assert "прибра" in I18N["uk"][k].lower() and "звільн" not in I18N["uk"][k].lower(), k


def test_out_of_date_and_no_ready_repeated():
    """M9: «out of date», and a reason after «ready, but cannot start» does not say «Ready» again."""
    assert I18N["en"]["job.block.stale"] == "The status is out of date."
    for lang, word in (("en", "Ready"), ("uk", "Готов")):
        for k in ("project.st.all_done", "project.st.no_file", "project.st.no_part"):
            assert not I18N[lang][k].startswith(word), (lang, k)


def test_durations_in_pages_are_translated_and_never_start_with_zero_hours():
    """M6: no hard-coded "h"/"min" in the templates."""
    for p in (ROOT / "app/web/templates").glob("*.html"):
        src = p.read_text(encoding="utf-8")
        assert not re.search(r"// 3600 \}\} [ht] ", src), p.name


# --- from test_before_1011.py: Small fixes before 1.0.11 from the translation review (2026-12-08).
def _src(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_decimals_follow_the_language():
    """1: kg on Stock and MB/GB on Firmware use the language's decimal sign."""
    assert '"dec": lambda v: dec_text(v, lang)' in _src("app/web/app.py")
    assert _src("app/web/templates/stock.html").count("dec(") == 4  # kg twice, and the price per piece in the rows (1.0.16)
    assert _src("app/web/templates/admin_firmware.html").count("dec(") == 2


# --- from test_final_1011.py: Three low findings from the final on-screen design check of 1.0.11 (2026-12-08).
def test_file_sizes_and_nozzles_use_the_languages_decimal_sign(web):  # noqa: F811
    """2: "2,6 KB" and "0,4 mm" in Ukrainian, "2.6 KB" and "0.4 mm" in English; values and units unchanged."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        upload(c, tmp)
        c.get("/lang/uk")
        uk = c.get("/files").text
        free = re.search(r'files-free">[^<]*<b>([^<]+)</b>', uk).group(1)  # the disk's free space, "579,4 GB"
        assert re.fullmatch(r"\d+,\d [KMGT]B", free) and "0,4 mm" in uk and "0.4 mm" not in uk
        c.get("/lang/en")
        en = c.get("/files").text
        free = re.search(r'files-free">[^<]*<b>([^<]+)</b>', en).group(1)
        assert re.fullmatch(r"\d+\.\d [KMGT]B", free) and "0.4 mm" in en


def test_no_types_follows_the_glossary():
    """3: "no connection", never "no contact"."""
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text(encoding="utf-8"))
    assert "no connection" in en["project.cov.no_types"] and "no contact" not in en["project.cov.no_types"]


# --- the same promises, read from the pages the app serves (2026-12-08, in place of searching the templates)
def test_the_archive_takes_a_file_dropped_anywhere_and_says_so(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/files").text
        assert "data-page-drop" in page
        # The hint is in the upload dialog, and "drop the file" shows over the page only while a file is dragged
        # (operator review 2026-12-09), not as a grey line in the toolbar
        assert '<span class="drop-hint">' + I18N["en"]["files.drop_anywhere"] + "</span>" in page
        assert page.index("drop-hint") > page.index('id="uploadDlg"')
        assert '<div class="page-drop" aria-hidden="true">' in page and I18N["en"]["files.drop_here"] in page


def test_the_archive_toolbar_has_one_filter_button_and_upload_at_the_top_right(web):  # noqa: F811
    """Operator review 2026-12-09: the six selects (four filters and the sort) are behind one Filter button with the
    number of active filters, as on Settings › Printers and Status; Upload is the page's main action in the head."""
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        page = c.get("/files").text
        head = page.split('<div class="panel-head">')[1].split("</div>")[0]
        assert 'class="btn primary files-upload-btn" data-dialog-open="uploadDlg"' in head
        bar = page.split('id="filesToolbar">')[1].split("</form>")[0]
        pop = bar.split('<details class="pop files-filter">')[1].split("</details>")[0]
        assert re.findall(r'<select name="(\w+)"', pop) == ["model", "material", "nozzle", "time", "sort", "order"]
        assert "<select" not in bar.replace(pop, "")
        assert "files-upload-btn" not in bar and "drop-hint" not in bar
        assert re.search(r'<summary class="btn">.*?Filter</summary>', pop, re.S)
        page = c.get("/files?material=PLA&time=short").text
        assert re.search(r'<summary class="btn on">.*?Filter <span class="tnum">\(2\)</span></summary>', page, re.S)
        assert ">" + I18N["en"]["wall.filter_clear"] + "</a>" in page
        # Kvalitet M2 (the operator): Apply in the menu, and nothing is sent when a choice changes
        assert '<button type="submit" class="btn primary">' + I18N["en"]["files.apply"] + "</button>" in page
        assert "data-autofilter-btn" not in page
        js = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "files.js").read_text()
        assert "form.submit()" not in js.split("details.files-filter")[1].split("})();")[0]
        assert 'e.key === "Escape" && pop.open' in js and "!pop.contains(e.target)" in js


def test_a_draft_that_was_active_before_can_be_cancelled_but_not_deleted(tmp_path):
    """L1: a draft that has been active has plates and counts; it is cancelled, never deleted."""
    from tests.conftest import login as _login
    c, jobs = _web(tmp_path)
    ps = jobs.projects
    fresh = ps.create("Fresh", user="ola")
    used = ps.create("Used", user="ola")
    ps.db.execute("UPDATE projects SET activated_at = '2026-12-01T10:00:00+00:00' WHERE id = ?", (used,))
    with c:
        _login(c, "ola", "operatør-passord-1")
        page = c.get(f"/projects/{fresh}").text
        assert 'value="delete"' in page and 'value="cancel"' not in page
        page = c.get(f"/projects/{used}").text
        assert 'value="cancel"' in page and 'value="delete"' not in page
