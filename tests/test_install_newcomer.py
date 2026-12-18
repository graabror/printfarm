"""The install guides and the installers as a newcomer reads them (1.0.14)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


OFF = re.compile(r"login (is )?(turned )?off|nobody logs in|no login|\bNobody\b|ніхто не входить|без входу|"
                 r"innlogging (er )?av|ingen logger inn", re.I)
OPERATOR = re.compile(r"\b(is|are|as|counts as|works as) (an )?operators?\b|як оператор|є оператор|er (en )?operatør", re.I)


def _said_as_operator(text: str) -> list:
    """Sentences that put login off (or Nobody) together with being an operator."""
    out = []
    for line in text.splitlines():
        for s in re.split(r"(?<=[.!?])\s+", line):
            if OFF.search(s) and OPERATOR.search(s):
                out.append(s.strip()[:160])
    return out


def test_nobody_is_said_to_make_every_device_an_administrator():
    """With login off the anonymous user is an administrator (app/web/access.py), so no text may call it an
    operator: every document and help page is scanned (Kvalitet N2), and the installers and app texts."""
    assert 'role="admin"' in (ROOT / "app" / "web" / "access.py").read_text()
    files = [f for base in ("docs", "app/web/help") for f in (ROOT / base).rglob("*")
             if f.is_file() and f.suffix in (".md", ".html")]
    files += [ROOT / f for f in ("README.md", "SECURITY.md", "packaging/usb/installer.sh", "packaging/usb/guide.html",
                                 "packaging/docker/install-docker.sh", "packaging/docker/install-docker.ps1")]
    files += sorted((ROOT / "app" / "web" / "i18n").glob("*.json"))
    wrong = {str(f.relative_to(ROOT)): hits for f in files if (hits := _said_as_operator(f.read_text(encoding="utf-8")))}
    assert wrong == {}, wrong
    for f in ("packaging/usb/installer.sh", "packaging/docker/install-docker.sh", "packaging/docker/install-docker.ps1"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "Chosen: No login. Every device treated as local has full administrator access." in t, f
        assert "1) No login. Every device treated as local has full administrator access." in t, f
    en = json.loads((ROOT / "app" / "web" / "i18n" / "en.json").read_text(encoding="utf-8"))
    assert "administrator" in en["access.open_help"] and "operator" not in en["access.open_help"]
    assert "адміністратором" in (ROOT / "app" / "web" / "help" / "user-guide.uk.md").read_text(encoding="utf-8")
    # The scan finds what it is for
    assert _said_as_operator("When nobody logs in, every device on the network works as an operator.")
    assert not _said_as_operator("Nobody else has a job queued on them | Operator |")


def test_install_from_the_stick_asks_desktop_or_text_and_names_the_admin_step():
    doc = (ROOT / "docs" / "operations" / "install-usb.md").read_text(encoding="utf-8")
    steps = doc.split("## Install from the stick on Linux")[1].split("\n## ")[0].split("\n### ")[0]
    assert "Do you see a desktop with windows on the printfarm machine?** Use line A" in steps
    assert "Only text, with no windows?** The machine does not open the stick by itself. Use line B" in steps
    assert "lsblk -rpno NAME,RM,TYPE" in steps and "sudo sh /media/*/*/printfarm-install-linux.sh" in steps
    # Operator 2026-12-11: printfarm-install-linux.sh asks no login or administrator; the first administrator is made
    # in the browser, and the page says so where the installation ends.
    assert "5. **Press Enter for `1`, \"Install printfarm on this machine\".**" in steps and "administrator" not in steps
    assert "Until an administrator exists, the first person to open printfarm can make one." in doc
    # The admin question is the installer's own: Enter alone gives admin, and not when nobody logs in
    inst = (ROOT / "packaging" / "usb" / "installer.sh").read_text()
    assert "First administrator'\\''s username (press Enter for admin)" in inst and 'if [ "$LOGIN" != off ]; then' in inst
    assert 'Use line B in step 3 of "Install from the stick on Linux"' in doc
    assert "FAT32 or exFAT" in doc


def test_the_first_visit_and_the_setup_code_are_named_where_an_install_ends():
    for f in ("README.md", "docs/operations/install-usb.md", "docs/operations/install-linux.md", "docs/operations/install-docker.md"):
        t = (ROOT / f).read_text(encoding="utf-8")
        assert "opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use" in t, f
        assert "printfarm setup-code" in t, f


def test_the_readme_says_who_must_log_in_is_chosen_at_install():
    t = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "`off` (default)" not in t
    assert "A new installation lets in only the local network, and devices there need no login" in t and "Settings › Remote access" in t
    assert "those outside always log in with their own account" in t and "only on a closed printer network" in t and "docs/operations/configuration.md" in t
    assert "**Yes** (recommended, the default)" in t  # E2: slicing is the default on the stick
    assert "`off` (типово)" not in (ROOT / "docs" / "uk" / "README.md").read_text(encoding="utf-8")
