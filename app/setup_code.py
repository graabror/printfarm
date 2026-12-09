"""The setup code: a one-time code that lets a browser make the first administrator
(docs/design/first-run-and-settings.md, 2a).

Making an administrator in the browser on the first visit would let whoever on the network comes first take the
farm. So the code lives only on the printfarm machine, in a file in the data folder that only the app's own user
can read, and `printfarm setup-code` prints it there. Whoever can read it could already run
`printfarm create-admin`; the code only lets them finish in the browser.

The code exists only while the farm has no active administrator, and it is used once.
"""
from __future__ import annotations

import hmac
import os
import secrets
from pathlib import Path
from typing import Optional, Union

NAME = "setup-code"
# No 0/O, 1/I/L: the code is read off a terminal and typed on a phone.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
LENGTH = 12


def path(data_dir: Path) -> Path:
    return Path(data_dir) / NAME


def _normal(code: str) -> str:
    return "".join(c for c in code.upper() if c.isalnum())


def show(code: str) -> str:
    """ABCD-EFGH-JKMN: easier to read off one screen and type on another."""
    c = _normal(code)
    return "-".join(c[i:i + 4] for i in range(0, len(c), 4))


def _write(p: Path) -> str:
    code = "".join(secrets.choice(ALPHABET) for _ in range(LENGTH))
    tmp = p.with_name(p.name + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(code + "\n")
    # Run as root (sudo printfarm setup-code), the file gets the data folder's owner, so the app can read it.
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        st = p.parent.stat()
        os.chown(str(tmp), st.st_uid, st.st_gid)
    os.replace(tmp, p)
    return code


def current(data_dir: Path, needed: bool) -> Optional[str]:
    """The code, made when there is none. None, and the file removed, when no code is needed (an active
    administrator exists)."""
    p = path(data_dir)
    if not needed:
        remove(data_dir)
        return None
    try:
        code = _normal(p.read_text(encoding="ascii"))
        if len(code) == LENGTH and all(c in ALPHABET for c in code):
            return code
    except (OSError, UnicodeDecodeError):
        pass
    _drop_claims(p)  # a new code: any claim left of the old one is dead (security final check, nit 1)
    return _write(p)


def matches(data_dir: Path, given: str) -> bool:
    """True when `given` is the code. Spaces, dashes and case do not matter."""
    try:
        code = _normal(path(data_dir).read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError):
        return False
    g = _normal(given)
    return len(code) == LENGTH and hmac.compare_digest(code.encode(), g.encode())


BUSY = "busy"  # the right code, but another attempt holds it at this moment


def _held_by_another(p: Path, given: str) -> bool:
    """True when `given` is the code that another attempt has claimed and not yet used or put back."""
    g = _normal(given)
    for other in p.parent.glob(f"{NAME}.claim-*"):
        try:
            code = _normal(other.read_text(encoding="ascii"))
        except (OSError, UnicodeDecodeError):
            continue
        if len(code) == LENGTH and hmac.compare_digest(code.encode(), g.encode()):
            return True
    return False


def claim(data_dir: Path, given: str) -> Union[Path, str, None]:
    """Take the code for this one attempt: the file is renamed first, so a second attempt at the same moment finds
    no code (security review of part 3, nit 2). Returns the claimed file when `given` is the code; the caller
    deletes it on success or puts it back with `restore`. A wrong code is put back at once, and None returned.
    The right code that loses the race to another attempt gives BUSY, which is not a wrong try (quality review)."""
    p = path(data_dir)
    mine = p.with_name(f"{NAME}.claim-{secrets.token_hex(6)}")
    try:
        os.rename(p, mine)
    except OSError:
        return BUSY if _held_by_another(p, given) else None
    try:
        code = _normal(mine.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError):
        code = ""
    if len(code) == LENGTH and hmac.compare_digest(code.encode(), _normal(given).encode()):
        return mine
    restore(mine)
    return None


def restore(claimed: Path) -> None:
    """Put a claimed code back, unless a new code has been made meanwhile."""
    p = claimed.with_name(NAME)
    try:
        if p.exists():
            claimed.unlink()
        else:
            os.rename(claimed, p)
    except OSError:
        pass


def _drop_claims(p: Path) -> None:
    """Claims left behind by an attempt that never finished (a crash between claim and use)."""
    for old in p.parent.glob(f"{NAME}.claim-*"):
        try:
            old.unlink()
        except OSError:
            pass


def remove(data_dir: Path) -> None:
    try:
        path(data_dir).unlink()
    except FileNotFoundError:
        pass
    _drop_claims(path(data_dir))
