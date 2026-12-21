"""File transfer to Bambu Lab over implicit FTPS (port 990), without starting a print.

Verified on P1S (fw 01.10.00.00, 2026-11-22):
- Implicit TLS with the same self-signed certificate as MQTT, so the fingerprint is checked here too.
- The data connection requires reuse of the TLS session from the control connection.
- After ``STOR`` the printer does not send TLS ``close_notify``. We therefore close the data channel without
  waiting for the TLS shutdown, and always confirm with ``SIZE``.

Synchronous code (``ftplib``); called via ``asyncio.to_thread`` from the adapter.
"""
from __future__ import annotations

import ftplib
import io
import re
import socket
import ssl
import zipfile
from typing import Any, Callable, Optional, Tuple

from app.i18n import Msg
from app.adapters.base import CertificateMismatch, PrinterUnreachable, UploadFailed

USERNAME = "bblp"
DEFAULT_PORT = 990
BLOCK = 64 * 1024


class ImplicitFTPS(ftplib.FTP_TLS):
    """FTP_TLS where the control connection is TLS from the first byte, and the data connection reuses the
    session.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._sock: Optional[socket.socket] = None

    @property
    def sock(self):  # type: ignore[override]
        return self._sock

    @sock.setter
    def sock(self, value) -> None:
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value, server_hostname=self.host)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):  # type: ignore[override]
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size

    def stor_without_unwrap(self, name: str, fp, progress: Optional[Callable[[int], None]] = None) -> str:
        self.voidcmd("TYPE I")
        conn = self.transfercmd(f"STOR {name}")
        sent = 0
        try:
            while True:
                buf = fp.read(BLOCK)
                if not buf:
                    break
                conn.sendall(buf)
                sent += len(buf)
                if progress:
                    progress(sent)
        finally:
            # No conn.unwrap(): the printer does not answer the TLS shutdown and we would wait until the
            # timeout.
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()
        return self.voidresp()


def _context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # self-signed; replaced by the fingerprint check
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def upload(
    host: str,
    port: int,
    access_code: str,
    expected_fingerprint: Optional[str],
    fingerprint_of: Callable[[bytes], str],
    local_path: str,
    remote_name: str,
    *,
    timeout_s: float = 30.0,
    context: Optional[ssl.SSLContext] = None,
) -> Tuple[int, bool]:
    """Transfer and return (confirmed size, existed before). Never overwrites an existing file.

    The name contains part of the file's SHA-256, so the same name and size is the same content. Then nothing
    is sent.
    """
    if not expected_fingerprint:
        raise UploadFailed(Msg("upload.err.cert_unknown"))
    ftp = ImplicitFTPS(context=context or _context(), timeout=timeout_s)
    try:
        try:
            ftp.connect(host, port)
        except (OSError, ssl.SSLError) as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc
        der = ftp.sock.getpeercert(binary_form=True)
        if not der or fingerprint_of(der) != expected_fingerprint:
            raise CertificateMismatch("The FTPS certificate differs from the stored one")
        try:
            ftp.login(USERNAME, access_code)
        except ftplib.error_perm as exc:
            raise UploadFailed(Msg("upload.err.auth")) from exc
        ftp.prot_p()
        ftp.voidcmd("TYPE I")
        with open(local_path, "rb") as f:
            local_size = f.seek(0, 2)
            f.seek(0)
            existing = _size(ftp, remote_name)
            if existing == local_size:
                return existing, True  # the same content is already on the printer
            if existing is not None:
                raise UploadFailed(Msg("upload.err.exists"))
            try:
                ftp.stor_without_unwrap(remote_name, f)
            except ftplib.error_temp as exc:
                # H2S answers 426 when the data channel is closed without a TLS shutdown, even though all
                # bytes were received. Accepted only when SIZE below confirms the full size; otherwise the
                # file is deleted.
                if not str(exc).startswith("426"):
                    _delete_quietly(ftp, remote_name)
                    raise UploadFailed(Msg("upload.err.broken", error=type(exc).__name__)) from exc
            except (ftplib.Error, OSError, EOFError) as exc:
                _delete_quietly(ftp, remote_name)
                raise UploadFailed(Msg("upload.err.broken", error=type(exc).__name__)) from exc
        remote_size = _size(ftp, remote_name)
        if remote_size != local_size:
            _delete_quietly(ftp, remote_name)
            raise UploadFailed(Msg("upload.err.size_deleted"))
        return remote_size, False
    except (ftplib.Error, EOFError, socket.timeout) as exc:
        raise UploadFailed(Msg("upload.err.ftps", error=type(exc).__name__)) from exc
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()


def _size(ftp: ImplicitFTPS, name: str) -> Optional[int]:
    try:
        return ftp.size(name)
    except ftplib.error_perm:
        return None  # 550: does not exist


def _delete_quietly(ftp: ImplicitFTPS, name: str) -> None:
    try:
        ftp.delete(name)
    except Exception:
        pass


# --- the image of the file being printed (K1, operator 2026-11-24) ---------------------------------------
# Bambu Studio puts the file on the printer's storage. Bambuddy (reference) fetches it over FTPS and reads
# "Metadata/plate_N.png". Here only the parts of the 3mf file (zip) that are needed are read: the end with the
# table of contents and the image itself, with REST + RETR. Nothing is written or deleted on the printer.
THUMB_DIRS = ("/cache", "", "/model")
THUMB_CHUNK = 256 * 1024
THUMB_MAX = 2 * 1024 * 1024
FULL_MAX = 128 * 1024 * 1024  # P1S does not support REST (502, seen 2026-11-24): then the whole file is downloaded, up to this


class _NoRest(Exception):
    """The printer does not accept REST (partial reading)."""


def thumb_candidates(job_file: Optional[str], job_name: Optional[str]) -> list:
    """Paths the file can be at, in the order they are tried."""
    out: list = []
    names: list = []
    if job_file and job_file.lower().endswith(".3mf"):
        if job_file.startswith("/"):
            out.append(job_file)
        names.append(job_file.rsplit("/", 1)[-1])
    if job_name:
        base = job_name.rsplit("/", 1)[-1]
        names += [base] if base.lower().endswith(".3mf") else [base + ".gcode.3mf", base + ".3mf"]
    for n in dict.fromkeys(names):
        for d in THUMB_DIRS:
            out.append(f"{d}/{n}")
    return list(dict.fromkeys(out))


class _RemoteFile(io.RawIOBase):
    """A readable and seekable file on the printer. Each piece is fetched with REST + RETR in its own FTPS
    connection.
    """

    def __init__(self, open_ftp: Callable[[], "ImplicitFTPS"], name: str, size: int) -> None:
        super().__init__()
        self._open, self._name, self._size, self._pos = open_ftp, name, size, 0
        self._blocks: dict = {}
        self.fetches = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self._pos, 2: self._size}[whence]
        self._pos = max(0, base + offset)
        return self._pos

    def _block(self, i: int) -> bytes:
        if i not in self._blocks:
            self._blocks[i] = _read_range(self._open, self._name, i * THUMB_CHUNK,
                                          min(THUMB_CHUNK, self._size - i * THUMB_CHUNK))
            self.fetches += 1
        return self._blocks[i]

    def readinto(self, b) -> int:
        n = min(len(b), self._size - self._pos)
        if n <= 0:
            return 0
        out = bytearray()
        while len(out) < n:
            i, off = divmod(self._pos + len(out), THUMB_CHUNK)
            blk = self._block(i)
            part = blk[off:off + n - len(out)]
            if not part:
                break
            out += part
        b[:len(out)] = out
        self._pos += len(out)
        return len(out)


def _read_range(open_ftp: Callable[[], "ImplicitFTPS"], name: str, start: int, length: int) -> bytes:
    ftp = open_ftp()
    try:
        ftp.voidcmd("TYPE I")
        try:
            conn = ftp.transfercmd(f"RETR {name}", rest=start or None)
        except ftplib.error_perm as exc:
            if start and str(exc)[:3] in ("500", "501", "502", "504"):
                raise _NoRest() from exc
            raise
        buf = bytearray()
        try:
            while len(buf) < length:
                part = conn.recv(min(BLOCK, length - len(buf)))
                if not part:
                    break
                buf += part
        finally:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            conn.close()  # as with STOR: do not wait for the TLS shutdown
        try:
            ftp.voidresp()
        except (ftplib.error_temp, ftplib.error_perm, EOFError, OSError):
            pass  # 426/451 when we close before the end is reached
        return bytes(buf)
    finally:
        try:
            ftp.close()
        except Exception:
            pass


def _opener(host: str, port: int, access_code: str, expected_fingerprint: Optional[str],
            fingerprint_of: Callable[[bytes], str], context: Optional[ssl.SSLContext],
            timeout_s: float) -> Callable[[], ImplicitFTPS]:
    """A new, logged-in FTPS connection with the certificate checked against the stored fingerprint."""
    ctx = context or _context()

    def open_ftp() -> ImplicitFTPS:
        if not expected_fingerprint:
            raise CertificateMismatch("No stored certificate for the printer")
        ftp = ImplicitFTPS(context=ctx, timeout=timeout_s)
        try:
            ftp.connect(host, port)
        except (OSError, ssl.SSLError) as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc
        der = ftp.sock.getpeercert(binary_form=True)
        if not der or fingerprint_of(der) != expected_fingerprint:
            ftp.close()
            raise CertificateMismatch("The FTPS certificate differs from the stored one")
        ftp.login(USERNAME, access_code)
        ftp.prot_p()
        return ftp
    return open_ftp


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                       "dec"), start=1)}
_LIST_LINE = re.compile(r"^([\-dl])\S*\s+\d+\s+\S+\s+\S+\s+(\d+)\s+(\w{3})\s+(\d{1,2})\s+(\d{4}|\d{1,2}:\d{2})\s+(.+)$")


def parse_list_line(line: str, this_year: int) -> Optional[dict]:
    """One line from ``LIST`` (Unix format, P2S 2026-11-26). Folders and links give None. A time without a year
    means this year (as ``ls`` shows files from the last six months).
    """
    m = _LIST_LINE.match(line.strip())
    if not m or m.group(1) != "-":
        return None
    month = _MONTHS.get(m.group(3).lower())
    if month is None:
        return None
    day, yt = int(m.group(4)), m.group(5)
    if ":" in yt:
        hh, mm = yt.split(":")
        mtime = f"{this_year:04d}-{month:02d}-{day:02d}T{int(hh):02d}:{int(mm):02d}"
    else:
        mtime = f"{int(yt):04d}-{month:02d}-{day:02d}"
    return {"name": m.group(6), "size": int(m.group(2)), "mtime": mtime}


def list_files(host: str, port: int, access_code: str, expected_fingerprint: Optional[str],
               fingerprint_of: Callable[[bytes], str], *, this_year: int, timeout_s: float = 20.0,
               context: Optional[ssl.SSLContext] = None) -> list:
    """K11: the print files (.3mf) in the root of the memory card. Read only (LIST)."""
    ftp = _opener(host, port, access_code, expected_fingerprint, fingerprint_of, context, timeout_s)()
    lines: list = []
    try:
        ftp.retrlines("LIST /", lines.append)
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
    out = [f for f in (parse_list_line(x, this_year) for x in lines) if f and f["name"].lower().endswith(".3mf")]
    return sorted(out, key=lambda f: f["mtime"], reverse=True)


def download(host: str, port: int, access_code: str, expected_fingerprint: Optional[str],
             fingerprint_of: Callable[[bytes], str], name: str, dest, *, max_bytes: int,
             timeout_s: float = 60.0, context: Optional[ssl.SSLContext] = None,
             progress: Optional[Callable[[int, Optional[int]], None]] = None) -> int:
    """K11: copy a file from the memory card to ``dest`` (read only: SIZE and RETR). Checks the size."""
    if "/" in name.strip("/") or name.strip() in ("", ".", ".."):
        raise ValueError("Invalid file name")
    open_ftp = _opener(host, port, access_code, expected_fingerprint, fingerprint_of, context, timeout_s)
    path = "/" + name.lstrip("/")
    ftp = open_ftp()
    try:
        ftp.voidcmd("TYPE I")
        size = _size(ftp, path)
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
    if not size:
        raise FileNotFoundError(name)
    if size > max_bytes:
        raise ValueError("The file is too large")
    got = 0
    with open(dest, "wb") as f:
        try:
            while got < size:  # in pieces with REST, so one connection is not open the whole time
                part = _read_range(open_ftp, path, got, min(DOWNLOAD_CHUNK, size - got))
                if not part:
                    break
                f.write(part)
                got += len(part)
                if progress:
                    progress(got, size)
        except _NoRest:  # the printer cannot resume in the middle of the file: fetch everything in one connection
            f.seek(0)
            f.truncate()
            data = _read_range(open_ftp, path, 0, size)
            f.write(data)
            got = len(data)
    if got != size:
        raise OSError(f"ufullstendig: {got} av {size} byte")
    return size


DOWNLOAD_CHUNK = 2 * 1024 * 1024  # progress in the panel for each piece


def plate_objects(text: str, plate: Optional[int]) -> Optional[int]:
    """The objects on the plate in ``Metadata/slice_info.config``: the ``<object>`` elements of the ``<plate>``
    whose index is ``plate`` (the only one when the plate is not known), without those the slicer skipped. Each
    copy is an element of its own. None when the file does not say (operator 2026-12-21, statistics). Split by
    hand, not with one pattern over the whole text, which could backtrack long on a large file."""
    plates = [part.split("</plate>", 1)[0] for part in text.split("<plate")[1:] if part[:1] in (">", " ", "\t", "\n")]
    if plate:
        want = [p for p in plates if re.search(r'key="index"\s+value="%d"' % int(plate), p)]
    else:
        want = plates if len(plates) == 1 else []
    if len(want) != 1:
        return None
    # [^<>] and not [^>]: a run of "<object " without ">" was quadratic, 125 s on 2 MB (Kvalitet 2, M1)
    kept = [o for o in re.findall(r"<object\b[^<>]*>", want[0]) if 'skipped="true"' not in o]
    return len(kept) or None


def fetch_plate_png(
    host: str,
    port: int,
    access_code: str,
    expected_fingerprint: Optional[str],
    fingerprint_of: Callable[[bytes], str],
    candidates: list,
    plate: Optional[int],
    *,
    timeout_s: float = 20.0,
    context: Optional[ssl.SSLContext] = None,
) -> Optional[bytes]:
    """PNG for the plate from the 3mf file on the printer, or None. Read only (SIZE and RETR)."""
    return fetch_plate(host, port, access_code, expected_fingerprint, fingerprint_of, candidates, plate,
                       timeout_s=timeout_s, context=context)[0]


def fetch_plate(
    host: str,
    port: int,
    access_code: str,
    expected_fingerprint: Optional[str],
    fingerprint_of: Callable[[bytes], str],
    candidates: list,
    plate: Optional[int],
    *,
    timeout_s: float = 20.0,
    context: Optional[ssl.SSLContext] = None,
) -> Tuple[Optional[bytes], Optional[int]]:
    """The PNG for the plate and the objects on it (``plate_objects``), each None when the file does not give
    it. Read only (SIZE and RETR), in one pass: the objects come from ``Metadata/slice_info.config`` in the same
    ZIP, only when it lies in the last piece, which is read anyway for the table of contents. A printer without
    REST (P1S) has the whole file read already for the image. So the count never costs a read of its own."""
    if not expected_fingerprint:
        return None, None
    open_ftp = _opener(host, port, access_code, expected_fingerprint, fingerprint_of, context, timeout_s)
    ftp = open_ftp()
    try:
        ftp.voidcmd("TYPE I")
        found = None
        for name in candidates:
            size = _size(ftp, name)
            if size:
                found = (name, size)
                break
    finally:
        try:
            ftp.quit()
        except Exception:
            ftp.close()
    if found is None:
        return None, None
    remote: Any = _RemoteFile(open_ftp, *found)
    data: Optional[bytes] = None
    objects: Optional[int] = None
    try:
        try:
            z = zipfile.ZipFile(remote)
        except _NoRest:
            if found[1] > FULL_MAX:
                return None, None
            remote = io.BytesIO(_read_range(open_ftp, found[0], 0, found[1]))
            z = zipfile.ZipFile(remote)
        with z:
            pngs = sorted(n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.png", n))
            want = f"Metadata/plate_{plate}.png" if plate else None
            name = want if want in pngs else (pngs[0] if pngs else None)
            if name is not None and z.getinfo(name).file_size <= THUMB_MAX:
                data = z.read(name)
            # Bambu Studio and OrcaSlicer write slice_info.config last, a few KB before the end: it is in the pieces
            # already read for the table of contents. Anywhere else it would cost a read of its own, so then it is
            # left (operator 2026-12-21: no extra read for the count).
            info = "Metadata/slice_info.config"
            if info in z.namelist():
                zi = z.getinfo(info)
                end = min(found[1], zi.header_offset + 30 + len(info) + 1024 + zi.compress_size)  # header and data
                read = isinstance(remote, io.BytesIO) or all(
                    i in remote._blocks for i in range(zi.header_offset // THUMB_CHUNK, (end - 1) // THUMB_CHUNK + 1))
                if read and zi.file_size <= THUMB_MAX:
                    try:  # a broken slice_info.config gives no count, and the image stays (Kvalitet 2, L1)
                        objects = plate_objects(z.read(info).decode("utf-8", "replace"), plate)
                    except Exception:  # noqa: BLE001 - zlib.error, an unknown compression, MemoryError
                        objects = None
    except (zipfile.BadZipFile, KeyError, ValueError):
        return (data if data and data[:8] == b"\x89PNG\r\n\x1a\n" else None), None
    return (data if data and data[:8] == b"\x89PNG\r\n\x1a\n" else None), objects
