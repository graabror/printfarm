"""The "…" on buttons (operator 2026-12-09, docs/glossary.md): only where a dialog opens, with no space before it."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "app" / "web" / "templates"


def test_a_button_that_asks_first_ends_in_an_ellipsis():
    """Every form with data-confirm opens a confirmation dialog: its button says so."""
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text(encoding="utf-8"))
    missing = []
    for p in sorted(TEMPLATES.glob("*.html")):
        s = p.read_text(encoding="utf-8")
        for m in re.finditer(r"<form\b[^>]*data-confirm=", s):
            seg = s[m.end():s.find("</form>", m.end())]
            b = re.search(r"<button\b[^>]*>(.*?)</button>", seg, re.S)
            # A button's words usually come from en.json: read them there, as the user sees them.
            label = re.sub(r"\{\{\s*t\('([^']+)'\)\s*\}\}", lambda k: en.get(k.group(1), ""), b.group(1)) if b else ""
            if b and "…" not in label:
                missing.append(f"{p.name}: {b.group(1).strip()}")
    assert missing == []


def test_no_space_before_the_ellipsis_on_a_button():
    spaced = []
    for p in sorted(TEMPLATES.glob("*.html")):
        for m in re.finditer(r"<button\b[^>]*>(.*?)</button>", p.read_text(encoding="utf-8"), re.S):
            if re.search(r"\s…", m.group(1)):
                spaced.append(f"{p.name}: {m.group(1).strip()}")
    assert spaced == []
    wall = (ROOT / "app/web/static/js/wall.js").read_text(encoding="utf-8")
    assert '" …"' not in wall and '" …</button>"' not in wall


def test_buttons_that_open_a_page_have_no_ellipsis_and_dialogs_have_one():
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text(encoding="utf-8"))
    assert en["control.start"] == "Start"  # opens the job's page
    assert en["detail.send_job"] == "Print on this printer"  # opens Files
    assert en["project.pick.on_status"] == "Choose on Status"  # opens Status
    assert en["project.new.open"] == "+ New project"  # folds the form open
    for k in ("print.open", "project.pick.open", "project.pick.open_pool", "files.upload_button", "feedback.button"):
        assert en[k].endswith("…") and not en[k].endswith(" …"), k
