"""Self-update with signed packages (step 10, docs/features/updates.md).

An update is one file, ``printfarm-update-<version>-<setup>-<architecture>.tar``, with:
- ``release.json``: format, version (Debian version), image tag, setup (``docker`` or ``deb``), architecture,
  changelog and sha256 for each file in the package
- ``release.sig``: Ed25519 signature over ``release.json`` with the release key (packaging/release.py)
- the package itself: the Docker image (``printfarm-<tag>-<arch>.tar``) or ``.deb``

The app accepts only packages signed with the key in ``app/update_key.py``, for the same setup and
architecture, and only newer versions than the one running. The sources are upload from a PC and USB stick
(``PRINTFARM_UPDATE_DIRS``).

The app runs without root and cannot replace itself. When the operator approves, the app takes a backup and
writes ``updates/approved/request.json``. A helper outside the app (``printfarm-update`` on the host for
Docker, ``printfarm-updater.service`` for .deb) checks the package again with ``printfarm update-verify``,
installs, waits for the app to answer, and rolls back to the previous version and the copy if it does not. The
result is written to ``updates/status.json``, which the app shows.

Docker Desktop on a Mac or a Windows PC (``printfarm-update-desktop`` and ``.ps1``, set up by the installers): the
container sees no USB stick there, so "Check USB stick" writes ``updates/approved/usb.json`` with an id, and the
helper copies the update files for this processor from the sticks into ``updates/usb/`` and answers in
``updates/usb/done.json`` with the same id. The helper says it is there in ``updates/helper.json``
(``{"desktop": 1}``); only then does an installation set up from ghcr.io (``PRINTFARM_UPDATE_MODE=pull``) take
packages.
"""
from __future__ import annotations

import base64
import calendar
import io
import hashlib
import json
import os
import platform
import re
import shutil
import tarfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.i18n import Msg

FORMAT = 1
MAX_BUNDLE = 2 << 30
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+~-]{0,200}$")
BUNDLE = re.compile(r"^printfarm-update-[A-Za-z0-9._+~-]+\.tar$")
MACHINE = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class UpdateError(Exception):
    def __init__(self, msg: Msg) -> None:
        super().__init__(msg.key)
        self.msg = msg


# --- versions (Debian comparison, like apt) -----------------------------------------------------------
def _order(c: str) -> int:
    if c == "~":
        return -1
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    i = j = 0
    while i < len(a) or j < len(b):
        while (i < len(a) and not a[i].isdigit()) or (j < len(b) and not b[j].isdigit()):
            ac = _order(a[i]) if i < len(a) and not a[i].isdigit() else 0
            bc = _order(b[j]) if j < len(b) and not b[j].isdigit() else 0
            if ac != bc:
                return -1 if ac < bc else 1
            i += 1 if i < len(a) and not a[i].isdigit() else 0
            j += 1 if j < len(b) and not b[j].isdigit() else 0
        ni, nj = i, j
        while ni < len(a) and a[ni].isdigit():
            ni += 1
        while nj < len(b) and b[nj].isdigit():
            nj += 1
        diff = int(a[i:ni] or 0) - int(b[j:nj] or 0)
        if diff:
            return -1 if diff < 0 else 1
        i, j = ni, nj
    return 0


def version_cmp(a: str, b: str) -> int:
    """Like ``dpkg --compare-versions``, without epoch: "~" sorts first, and ``+g<sha>`` does not count."""
    def split(v: str) -> str:
        return v.split("+", 1)[0]
    return _cmp_part(split(a), split(b))


# --- denne installasjonen ---------------------------------------------------------------------------------
def installed() -> Dict[str, str]:
    """What is running: from ``/opt/printfarm/release.json`` (put there by the build scripts). In development
    "dev".
    """
    p = Path(__file__).resolve().parents[1] / "release.json"
    arch = MACHINE.get(platform.machine().lower(), platform.machine().lower())
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return {"version": str(d["version"]), "kind": str(d["kind"]), "arch": str(d.get("arch") or arch),
                "tag": str(d.get("tag") or "")}
    except (OSError, ValueError, KeyError):
        from app import __version__
        return {"version": __version__.replace("-", "~"), "kind": "dev", "arch": arch, "tag": ""}


# --- check of a package ---------------------------------------------------------------------------------
def public_key() -> Any:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from app.update_key import PUBLIC_KEY
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY))


MAX_MEMBERS = 16  # release.json, release.sig and the payloads: a package has three
MAX_META = 1 << 20  # release.json and release.sig


def inspect(path: Path, key: Any = None) -> Dict[str, Any]:
    """Checks the signature and checksums. Gives the content of ``release.json``. Raises ``UpdateError``."""
    from cryptography.exceptions import InvalidSignature
    path = Path(path)
    try:
        if path.stat().st_size > MAX_BUNDLE:
            raise UpdateError(Msg("update.err.size"))
        t = tarfile.open(path, "r:")
    except (OSError, tarfile.TarError):
        raise UpdateError(Msg("update.err.format")) from None
    with t:
        # Read before the signature is checked, so bounded: a few plain members, small metadata (second opinion G7)
        members = {}
        for m in t:
            if (len(members) >= MAX_MEMBERS or not m.isfile() or m.sparse is not None or not NAME.match(m.name)
                    or m.name in members):
                raise UpdateError(Msg("update.err.format"))
            members[m.name] = m
        if "release.json" not in members or "release.sig" not in members \
                or members["release.json"].size > MAX_META or members["release.sig"].size > MAX_META:
            raise UpdateError(Msg("update.err.format"))
        raw = t.extractfile(members["release.json"]).read()  # type: ignore[union-attr]
        sig = t.extractfile(members["release.sig"]).read()  # type: ignore[union-attr]
        try:
            (key or public_key()).verify(base64.b64decode(sig.strip()), raw)
        except (InvalidSignature, ValueError):
            raise UpdateError(Msg("update.err.signature")) from None
        try:
            info = json.loads(raw)
            files: Dict[str, str] = dict(info["files"])
            ok = (info.get("format") == FORMAT and isinstance(info.get("version"), str)
                  and info.get("kind") in ("docker", "deb") and info.get("arch") in ("amd64", "arm64"))
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok or set(files) != set(members) - {"release.json", "release.sig"} or not files:
            raise UpdateError(Msg("update.err.format"))
        for name, want in files.items():
            h = hashlib.sha256()
            f = t.extractfile(members[name])
            for chunk in iter(lambda: f.read(1 << 20), b""):  # type: ignore[union-attr]
                h.update(chunk)
            if h.hexdigest() != want:
                raise UpdateError(Msg("update.err.checksum", name=name))
    return info


def _try_inspect(path: Path, key: Any = None) -> Any:
    """``inspect``, but the error is returned instead of raised (for lists of packages)."""
    try:
        return inspect(path, key)
    except UpdateError as exc:
        return exc


DISMISSABLE = ("failed", "rolled_back", "skipped")
NOT_NEWER = 4  # update-verify --request: the package is not newer than what runs; the helper skips it calmly


def fits(info: Dict[str, Any], here: Optional[Dict[str, str]] = None) -> Optional[Msg]:
    """Why the package cannot be installed here, or ``None``."""
    here = here or installed()
    if here["kind"] == "dev":
        return Msg("update.why.dev")
    if info["kind"] != here["kind"]:
        return Msg("update.why.kind", kind=info["kind"], here=here["kind"])
    if info["arch"] != here["arch"]:
        return Msg("update.why.arch", arch=info["arch"], here=here["arch"])
    if version_cmp(info["version"], here["version"]) <= 0:
        return Msg("update.why.older", version=info["version"])
    return None


# --- store for packages and requests ---------------------------------------------------------------------
class UpdateStore:
    def __init__(self, data_dir: Path, usb_dirs: Optional[Iterable[str]] = None) -> None:
        self.root = Path(data_dir) / "updates"
        self.staged = self.root / "staged"
        self.approved = self.root / "approved"
        env = os.environ.get("PRINTFARM_UPDATE_DIRS", "")
        self.usb_dirs = [Path(d) for d in (usb_dirs if usb_dirs is not None else env.split(":")) if d]
        # The check reads the whole package (checksum of hundreds of MB). The result is remembered per file as
        # long as the size and modification time are the same, so the update page does not freeze the app for
        # everyone (measured 2026-12-01: 1.5–2.2 s). The helper checks the package again in a separate process
        # before installation (update-verify --request).
        self._inspected: Dict[str, Tuple[Tuple[int, int], Any]] = {}

    # --- Docker Desktop (Mac, Windows): the helper on the computer reads the USB stick ------------------------
    def desktop(self) -> bool:
        """Has the helper for Docker Desktop said that it is there (``updates/helper.json``)?"""
        try:
            d = json.loads((self.root / "helper.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(d, dict) and isinstance(d.get("desktop"), int) and d["desktop"] >= 1

    @property
    def usb_in(self) -> Path:
        return self.root / "usb"

    def ask_usb(self, user: str) -> str:
        """Asks the helper to copy the update files from the USB sticks into ``updates/usb``. Returns the id the
        helper answers with."""
        self._mk()
        rid = os.urandom(8).hex()
        req = {"id": rid, "by": user, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        tmp = self.approved / "usb.json.part"
        tmp.write_text(json.dumps(req), encoding="utf-8")
        os.replace(tmp, self.approved / "usb.json")
        return rid

    def usb_answer(self, rid: str) -> Optional[Dict[str, Any]]:
        """The helper's answer to the request ``rid``, or None while it has not answered."""
        try:
            d = json.loads((self.usb_in / "done.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return d if isinstance(d, dict) and d.get("id") == rid else None

    def cancel_usb(self, rid: str) -> None:
        """Withdraws the request ``rid``, but not a newer one that took its place (a second click, another admin)."""
        req = self.approved / "usb.json"
        try:
            d = json.loads(req.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(d, dict) and d.get("id") == rid:
            req.unlink(missing_ok=True)

    def installing(self, max_age_s: float = 1800.0) -> bool:
        """True while the helper says an install runs (status.json "running", written within ``max_age_s``): it
        then reads no USB stick until it is done. An older "running" is from a helper that was stopped."""
        st = self.status() or {}
        if st.get("state") != "running":
            return False
        try:
            at = calendar.timegm(time.strptime(str(st.get("at")), "%Y-%m-%dT%H:%M:%SZ"))
        except (TypeError, ValueError):
            return False
        return time.time() - at < max_age_s

    def take_usb(self, key: Any = None) -> List[Dict[str, Any]]:
        """Checks what the helper copied from the stick, like a stick on Linux, and empties ``updates/usb``."""
        try:
            return self.scan_usb(key, dirs=[self.usb_in])
        finally:
            # The helper empties the folder at its next copy too, so a file the app may not remove is no harm
            if self.usb_in.is_dir() and not self.usb_in.is_symlink():
                for p in self.usb_in.iterdir():
                    if p.is_file() or p.is_symlink():
                        try:
                            p.unlink(missing_ok=True)
                        except OSError:
                            pass

    def _mk(self) -> None:
        for d in (self.staged, self.approved):
            d.mkdir(parents=True, exist_ok=True)

    def add(self, src: Path, key: Any = None) -> Dict[str, Any]:
        """Checks the package and puts it in ``staged``. ``src`` is not deleted (USB stick) unless it is in
                ``updates/`` (upload).
        """
        info = inspect(src, key)
        self._mk()
        name = f"printfarm-update-{info['version']}-{info['kind']}-{info['arch']}.tar"
        if not BUNDLE.match(name):
            raise UpdateError(Msg("update.err.format"))
        dest = self.staged / name
        tmp = dest.with_suffix(".part")
        if Path(src).resolve().parent == self.root.resolve():
            os.replace(src, tmp)
        else:
            shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
        return {**info, "file": name}

    def scan_usb(self, key: Any = None, dirs: Optional[Iterable[Path]] = None) -> List[Dict[str, Any]]:
        """Looks for ``printfarm-update/*.tar`` (or packages directly in the folder) on mounted USB sticks."""
        found: List[Dict[str, Any]] = []
        for base in (self.usb_dirs if dirs is None else list(dirs)):
            cands: List[Path] = []
            for pattern in ("printfarm-update-*.tar", "*/printfarm-update-*.tar", "*/printfarm-update/printfarm-update-*.tar",
                            "*/*/printfarm-update/printfarm-update-*.tar", "printfarm-update/printfarm-update-*.tar"):
                cands += sorted(base.glob(pattern))
            for p in dict.fromkeys(cands):
                try:
                    found.append(self.add(p, key))
                except UpdateError as exc:
                    found.append({"file": p.name, "error": exc.msg})
        return found

    def candidates(self, key: Any = None, here: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
        """The packages in ``staged``, newest first, with the reason if they cannot be installed."""
        out = []
        for p in sorted(self.staged.glob("printfarm-update-*.tar")) if self.staged.is_dir() else []:
            res = self._inspect_cached(p, key)
            if isinstance(res, UpdateError):
                out.append({"file": p.name, "error": res.msg})
                continue
            out.append({**res, "file": p.name, "why_not": fits(res, here)})
        if key is None:  # forget packages that are no longer in staged
            present = {c["file"] for c in out}
            for gone in [n for n in self._inspected if n not in present]:
                del self._inspected[gone]
        good = sorted((c for c in out if "version" in c), key=lambda c: _Key(c["version"]), reverse=True)
        return good + [c for c in out if "version" not in c]

    def _inspect_cached(self, p: Path, key: Any) -> Any:
        """``inspect`` for a package in ``staged``: the result (or the error) is remembered until the file
        changes.
        """
        if key is not None:
            return _try_inspect(p, key)
        try:
            st = p.stat()
        except OSError:
            return UpdateError(Msg("update.err.missing"))
        stamp = (st.st_size, st.st_mtime_ns)
        hit = self._inspected.get(p.name)
        if hit is None or hit[0] != stamp:
            hit = self._inspected[p.name] = (stamp, _try_inspect(p))
        return dict(hit[1]) if isinstance(hit[1], dict) else hit[1]

    def remove(self, name: str) -> None:
        if BUNDLE.match(name):
            (self.staged / name).unlink(missing_ok=True)
            self._inspected.pop(name, None)

    def old(self, here: Optional[Dict[str, str]] = None) -> List[str]:
        """The packages in ``staged`` that are not newer than what runs, so they can never be installed here.
        A package that is waiting to be installed is never among them."""
        here = here or installed()
        waiting = str((self.request() or {}).get("file") or "").rsplit("/", 1)[-1]
        return [c["file"] for c in self.candidates(here=here)
                if "version" in c and c["file"] != waiting and version_cmp(c["version"], here["version"]) <= 0]

    def remove_old(self, here: Optional[Dict[str, str]] = None) -> int:
        names = self.old(here)
        for name in names:
            self.remove(name)
        return len(names)

    def request(self) -> Optional[Dict[str, Any]]:
        p = self.approved / "request.json"
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def approve(self, name: str, user: str, backup: Optional[str], info: Dict[str, Any]) -> Dict[str, Any]:
        if not BUNDLE.match(name) or not (self.staged / name).is_file():
            raise UpdateError(Msg("update.err.missing"))
        if self.request():
            raise UpdateError(Msg("update.err.pending"))
        self._mk()
        req = {"file": f"staged/{name}", "version": info["version"], "tag": info.get("tag") or "",
               "kind": info["kind"], "arch": info["arch"], "backup": backup, "by": user,
               "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        tmp = self.approved / "request.json.part"
        tmp.write_text(json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.approved / "request.json")
        return req

    def cancel(self) -> None:
        (self.approved / "request.json").unlink(missing_ok=True)

    def drop_stale(self, here: Optional[Dict[str, str]] = None) -> Optional[str]:
        """Remove a waiting request whose version, or a newer one, already runs, and return its version.

        It can only fail at the helper (feedback from a test installation 2026-12-08: a request left from before the
        helper was installed, then the same version installed by hand, showed "Failed"). Kept while the helper
        is installing it, and never in development."""
        req = self.request()
        here = here or installed()
        if not req or here["kind"] == "dev":
            return None
        version = str(req.get("version") or "")
        helper = self.status() or {}
        if helper.get("state") == "running" and helper.get("version") == version:
            return None
        if not version or version_cmp(version, here["version"]) > 0:
            return None
        self.cancel()
        return version

    def dismiss_status(self) -> bool:
        """Remove the helper's last message when it is a finished one (failed, rolled back or not needed). The
        folder belongs to the app, so this works also when the helper wrote the file as root."""
        if (self.status() or {}).get("state") not in DISMISSABLE:
            return False
        (self.root / "status.json").unlink(missing_ok=True)
        return True

    def status(self) -> Optional[Dict[str, Any]]:
        """The latest message from the helper: ``{"state": "running"|"ok"|"rolled_back"|"failed"|"skipped", "version",
        "at", "detail"}``.
        """
        try:
            d = json.loads((self.root / "status.json").read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None


class _Key:
    def __init__(self, v: str) -> None:
        self.v = v

    def __lt__(self, other: "_Key") -> bool:
        return version_cmp(self.v, other.v) < 0


def sign_release(info: Dict[str, Any], payload: Dict[str, Path], private_key: Any, out: Path) -> Path:
    """Makes an update package (used by packaging/release.py and the tests)."""
    files = {}
    for name, p in payload.items():
        if not NAME.match(name):
            raise ValueError(f"invalid file name: {name}")
        files[name] = _sha_file(Path(p))
    doc = {**info, "format": FORMAT, "files": files}
    raw = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
    sig = base64.b64encode(private_key.sign(raw)) + b"\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out, "w", format=tarfile.PAX_FORMAT) as t:
        for name, data in (("release.json", raw), ("release.sig", sig)):
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode, ti.mtime = len(data), 0o644, int(doc.get("epoch") or 0)
            t.addfile(ti, io.BytesIO(data))
        for name, p in payload.items():
            ti = t.gettarinfo(str(p), arcname=name)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            ti.mode = 0o644
            with open(p, "rb") as f:
                t.addfile(ti, f)
    return out


def _sha_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
