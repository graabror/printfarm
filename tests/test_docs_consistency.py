"""The documents a user reads say the same as the app (docs/release-checklist.md, "What the tests check").

- Every setting (environment variable) the code reads is described in docs/operations/configuration.md, and
  the page describes no setting that is gone.
- A page named as "Settings › X" exists under that name in the settings menu.
- A button or page name written in bold in the user guide is a text the app has.
- The version is the same in the app, the package, the README and the changelog.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DOC = ROOT / "docs" / "operations" / "configuration.md"
GUIDE = ROOT / "app" / "web" / "help" / "user-guide.md"
EN = json.loads((ROOT / "app" / "web" / "i18n" / "en.json").read_text(encoding="utf-8"))

# What a user or an administrator reads now. Plans, test logs and old reports are records and are left out.
CURRENT_DOCS = ([ROOT / "README.md", GUIDE, ROOT / "docs" / "glossary.md", ROOT / "docs" / "operator-setup.md",
                 ROOT / "packaging" / "usb" / "guide.html"]
                + sorted((ROOT / "docs" / "features").glob("*.md"))
                + [ROOT / "docs" / "operations" / f"{n}.md" for n in
                   ("configuration", "deb", "docker", "ghcr", "install-docker", "install-linux", "install-usb", "update", "usb")])

VAR = re.compile(r"\b((?:PRINTFARM|ORCA_GATE)_[A-Z][A-Z0-9_]*[A-Z0-9]|ORCA_GUI_IMAGE)\b")
CODE_DIRS = ("app", "slicer", "packaging", "scripts")
CODE_ENDINGS = (".py", ".sh", ".ps1", ".yaml", ".yml", ".env", ".service", ".path", "")
SKIP_PARTS = {"__pycache__", "third-party", "node_modules"}
# Names that match the pattern but are not settings: Python constants and a placeholder in a help text.
NOT_SETTINGS = {"PRINTFARM_VERSION", "PRINTFARM_UPDATE", "ORCA_GATE_KEY", "PRINTFARM_SLICER"}


def variables_in_code() -> set:
    found = set()
    for d in CODE_DIRS:
        for p in (ROOT / d).rglob("*"):
            if not p.is_file() or SKIP_PARTS & set(p.parts) or p.suffix not in CODE_ENDINGS:
                continue
            if p.name == "guide.html":
                continue
            try:
                text = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            found |= set(VAR.findall(text))
    return found - NOT_SETTINGS


def variables_in_doc() -> set:
    text = CONFIG_DOC.read_text(encoding="utf-8")
    return {m.group(1) for m in re.finditer(r"`([A-Z][A-Z0-9_]+)(?:=[^`]*)?`", text) if VAR.fullmatch(m.group(1))}


def test_every_setting_in_the_code_is_in_the_configuration_reference():
    missing = sorted(variables_in_code() - variables_in_doc())
    assert missing == [], f"describe these in docs/operations/configuration.md: {missing}"


def test_the_configuration_reference_names_no_setting_that_is_gone():
    gone = sorted(variables_in_doc() - variables_in_code())
    assert gone == [], f"not read by any code any more: {gone}"


def settings_pages() -> set:
    """The names in the settings menu, as the English app shows them."""
    tpl = (ROOT / "app" / "web" / "templates" / "settings_base.html").read_text(encoding="utf-8")
    keys = re.findall(r"<a href=\"[^\"]+\"[^>]*>\{\{ t\('([a-z_.]+)'\) \}\}", tpl)
    assert len(keys) >= 15, keys
    return {EN[k] for k in keys}


def test_settings_pages_named_in_the_docs_exist():
    pages = settings_pages()
    names = sorted(pages, key=len, reverse=True)
    wrong = []
    for doc in CURRENT_DOCS:
        text = doc.read_text(encoding="utf-8")
        for m in re.finditer(r"(?<!GitHub › )Settings › ([A-Z][A-Za-z ]{1,24})", text):
            if not any(m.group(1).startswith(n) for n in names):
                wrong.append(f"{doc.relative_to(ROOT)}: Settings › {m.group(1).strip()}")
        for arrow in ("Settings → ", "Settings > ", "Settings -> "):
            for m in re.finditer(re.escape(arrow) + r"([A-Z][a-z]+(?: [a-z]+)?)", text):
                if m.group(1) in pages:  # the printers' own menus use arrows too; only the app's pages count
                    wrong.append(f"{doc.relative_to(ROOT)}: write “Settings › {m.group(1)}”, not “{m.group(0)}”")
    assert wrong == []


def test_bold_names_in_the_user_guide_are_texts_the_app_has():
    """In the guide, bold marks what the reader looks for on the screen. A bold sentence (ending in a full stop
    or a colon) is emphasis and is not checked.
    """
    texts = set(EN.values())
    pages = settings_pages()
    wrong = []
    for term in re.findall(r"\*\*([^*]+)\*\*", GUIDE.read_text(encoding="utf-8")):
        if term.endswith((".", ":")):
            continue
        if term.startswith("Settings › "):
            ok = term[len("Settings › "):] in pages
        else:
            ok = term in texts
        if not ok:
            wrong.append(term)
    assert wrong == [], f"not a text in app/web/i18n/en.json: {wrong}"


def test_the_version_is_the_same_everywhere():
    import app
    v = app.__version__
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
    assert pyproject == v.replace("-rc.", "rc").replace("-beta.", "b").replace("-alpha.", "a"), (pyproject, v)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"Version {v}" in readme, "the version line in README.md"
    first = re.search(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M).group(1)
    assert first == v, f"the newest section in CHANGELOG.md is {first}, the app is {v}"


def test_the_user_guide_is_linked_where_people_start():
    assert "app/web/help/user-guide.md" in (ROOT / "README.md").read_text(encoding="utf-8")
    assert "configuration.md" in GUIDE.read_text(encoding="utf-8")
