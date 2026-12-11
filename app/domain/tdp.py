"""TDP packages from TDP Builder (docs/features/quality-records.md, "TDP packages").

A TDP (Technical Data Package) is a zip released by TDP Builder: manifest.json (the package hash is its SHA-256),
PACKAGE.sha256, the files in numbered folders and authorisations/*.json. Importing one checks every file against
the manifest, puts each sliced file in Files › TDP › <project> v<N> and remembers which package and sliced variant
the file belongs to (table ``tdp_links``, keyed on the file's SHA-256). A quality record of such a file carries a
``tdp`` block in record.json, so TDP Builder can read the record back and qualify the variant.

Nothing is ever printed or changed by an import. Like the quality records, the table is made by ``ensure_schema``
so user_version is unchanged and a stock printfarm still opens the database.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tdp_links (
    id INTEGER PRIMARY KEY,
    file_sha256 TEXT NOT NULL,
    file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
    file_name TEXT NOT NULL,
    package_id TEXT NOT NULL,
    package_name TEXT NOT NULL,
    package_version INTEGER NOT NULL,
    package_hash TEXT NOT NULL,
    variant_id TEXT NOT NULL,
    variant_label TEXT NOT NULL DEFAULT '',
    parts TEXT NOT NULL DEFAULT '[]',
    printer_model TEXT NOT NULL DEFAULT '',
    nozzle TEXT NOT NULL DEFAULT '',
    material TEXT NOT NULL DEFAULT '',
    decision TEXT NOT NULL DEFAULT '',
    decision_by TEXT NOT NULL DEFAULT '',
    imported_by TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    UNIQUE (file_sha256, package_hash, variant_id)
);
CREATE INDEX IF NOT EXISTS tdp_links_file ON tdp_links(file_sha256)
"""
MAX_ENTRIES = 20000
MAX_TOTAL = 8 * 1024 ** 3
MAX_MANIFEST = 64 * 1024 * 1024
ROOT_FOLDER = "TDP"


class TdpError(Exception):
    """key is an i18n key (en.json ``tdp.err.*``)."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def ensure_schema(db: Any) -> None:
    with db.transaction(immediate=True):
        for stmt in SCHEMA_SQL.split(";"):
            if stmt.strip():
                db._conn.execute(stmt)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe(rel: str) -> Optional[str]:
    """A path inside the package, or None for anything that could leave it."""
    rel = (rel or "").replace("\\", "/")
    p = PurePosixPath(rel)
    if not rel or rel.startswith("/") or any(x in ("", "..") for x in p.parts) or ":" in p.parts[0]:
        return None
    return p.as_posix()


def _hash_entry(z: zipfile.ZipFile, name: str, dest: Optional[Path] = None) -> Tuple[str, int]:
    h = hashlib.sha256()
    n = 0
    out = open(dest, "wb") if dest is not None else None
    try:
        with z.open(name) as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
                n += len(chunk)
                if out is not None:
                    out.write(chunk)
    finally:
        if out is not None:
            out.close()
    return h.hexdigest(), n


def read_package(path: Path) -> Dict[str, Any]:
    """Open a TDP zip and check it. Returns {"prefix", "manifest", "hash", "decisions", "warnings"}.

    Every file listed in the manifest must be in the zip with the same SHA-256 and size; otherwise TdpError. The
    report and authorisations are outside the package hash (they are written after the release) and are only read.
    """
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise TdpError("tdp.err.not_zip") from exc
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL:
            raise TdpError("tdp.err.too_large")
        names = {i.filename for i in infos if not i.is_dir()}
        cands = sorted((n for n in names if n == "manifest.json" or
                        (n.endswith("/manifest.json") and n.count("/") == 1)), key=len)
        if not cands:
            raise TdpError("tdp.err.no_manifest")
        mname = cands[0]
        prefix = mname[: -len("manifest.json")]
        if z.getinfo(mname).file_size > MAX_MANIFEST:
            raise TdpError("tdp.err.too_large")
        raw = z.read(mname)
        try:
            m = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise TdpError("tdp.err.manifest") from exc
        if not isinstance(m, dict) or not str(m.get("manifest_schema", "")).startswith("tdp-builder-manifest/"):
            raise TdpError("tdp.err.manifest")
        phash = hashlib.sha256(raw).hexdigest()
        warnings: List[str] = []
        if prefix + "PACKAGE.sha256" in names:
            stated = z.read(prefix + "PACKAGE.sha256").decode("utf-8", "replace").split()
            if not stated or stated[0].lower() != phash:
                raise TdpError("tdp.err.package_hash")
        else:
            warnings.append("no_package_sha256")
        for a in list(m.get("artifacts") or []) + list(m.get("data_files") or []):
            rel = _safe(str(a.get("path", "")))
            if rel is None or prefix + rel not in names:
                raise TdpError("tdp.err.missing", name=str(a.get("path", "")))
            sha, size = _hash_entry(z, prefix + rel)
            if sha != a.get("sha256") or (a.get("size") is not None and size != a.get("size")):
                raise TdpError("tdp.err.changed", name=rel)
        decisions: Dict[str, Dict[str, Any]] = {}
        for n in sorted(names):
            if not n.startswith(prefix + "authorisations/") or not n.endswith(".json"):
                continue
            if z.getinfo(n).file_size > 1024 * 1024:
                continue
            try:
                d = json.loads(z.read(n).decode("utf-8"))
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "authorisation" or d.get("package_id") != m.get("package_id"):
                continue
            vid = str(d.get("variant_id", ""))
            prev = decisions.get(vid)
            if prev is None or (str(d.get("time", "")), n) >= (str(prev.get("time", "")), prev.get("_file", "")):
                decisions[vid] = dict(d, _file=n)
    return {"prefix": prefix, "manifest": m, "hash": phash, "decisions": decisions, "warnings": warnings}


class TdpService:
    def __init__(self, db: Any, archive: Any, *, audit: Optional[Callable[..., None]] = None) -> None:
        self.db = db
        self.archive = archive
        self._audit = audit or (lambda *a, **k: None)
        ensure_schema(db)

    # --- import ---------------------------------------------------------------------------------
    def import_zip(self, path: Path, user: str) -> Dict[str, Any]:
        pkg = read_package(path)
        m = pkg["manifest"]
        variants = [v for v in (m.get("variants") or []) if v.get("sliced_file") and v.get("sliced_sha256")]
        if not variants:
            raise TdpError("tdp.err.no_variants")
        project = (m.get("project") or {}).get("name") or "TDP"
        version = int(m.get("package_version") or 0)
        folder_id = self._folder(f"{project} v{version}", user)
        out: List[Dict[str, Any]] = []
        work = Path(tempfile.mkdtemp(prefix="pf-tdp-", dir=str(self.archive.files_dir)))
        try:
            with zipfile.ZipFile(path) as z:
                for v in variants:
                    rel = _safe(v["sliced_file"])
                    tmp = work / "file"
                    sha, _ = _hash_entry(z, pkg["prefix"] + rel, tmp)
                    if sha != v["sliced_sha256"]:  # read_package checked it already; never trust twice-read data
                        raise TdpError("tdp.err.changed", name=rel)
                    name = PurePosixPath(rel).name
                    existed = self.db.one("SELECT id FROM files WHERE sha256 = ? AND deleted_at IS NULL", (sha,))
                    file_id = self.archive.add(tmp, name, user, folder_id)
                    dec = pkg["decisions"].get(v.get("variant_id", ""))
                    if dec:
                        decision, by = str(dec.get("decision", "")), str((dec.get("acknowledgement") or {}).get("name", ""))
                    else:
                        at = v.get("authorisation_at_release") or {}
                        decision, by = str(at.get("authorisation", "")), str(at.get("decided_by", ""))
                    parts = sorted({str(i.get("internal_id") or i.get("object") or "")
                                    for pl in v.get("plates") or [] for i in pl.get("items") or []} - {""})
                    with self.db.transaction(immediate=True):
                        self.db._conn.execute(
                            "INSERT INTO tdp_links (file_sha256, file_id, file_name, package_id, package_name, "
                            "package_version, package_hash, variant_id, variant_label, parts, printer_model, nozzle, "
                            "material, decision, decision_by, imported_by, imported_at) "
                            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                            "ON CONFLICT (file_sha256, package_hash, variant_id) DO UPDATE SET file_id = excluded.file_id, "
                            "decision = excluded.decision, decision_by = excluded.decision_by",
                            (sha, file_id, name, str(m.get("package_id", "")), project, version, pkg["hash"],
                             str(v.get("variant_id", "")), str(v.get("label", "")), json.dumps(parts),
                             str(v.get("printer_model", "")), str(v.get("nozzle", "")), str(v.get("material", "")),
                             decision, by, user, _now()))
                    out.append({"variant_id": v.get("variant_id"), "label": v.get("label"), "file_id": file_id,
                                "file_name": name, "sha256": sha, "decision": decision, "new": existed is None,
                                "printer_model": v.get("printer_model", "")})
        finally:
            shutil.rmtree(work, ignore_errors=True)
        self._audit(user, "tdp_imported", pkg["hash"][:16], f"{project} v{version}: {len(out)} sliced file(s)")
        return {"project": project, "version": version, "hash": pkg["hash"], "folder_id": folder_id,
                "variants": out, "warnings": pkg["warnings"], "state": m.get("state", "")}

    def _folder(self, name: str, user: str) -> int:
        root = next((f for f in self.archive.folders(None) if f["name"].lower() == ROOT_FOLDER.lower()), None)
        root_id = root["id"] if root else self.archive.create_folder(ROOT_FOLDER, None, user)
        name = " ".join(name.replace("/", "-").split())[:80] or "TDP"
        sub = next((f for f in self.archive.folders(root_id) if f["name"].lower() == name.lower()), None)
        return sub["id"] if sub else self.archive.create_folder(name, root_id, user)

    # --- read -----------------------------------------------------------------------------------
    @staticmethod
    def _decode(r: Any) -> Dict[str, Any]:
        d = {k: r[k] for k in r.keys()}
        try:
            d["parts"] = json.loads(d.get("parts") or "[]")
        except ValueError:
            d["parts"] = []
        return d

    def links(self, sha256: str) -> List[Dict[str, Any]]:
        if not sha256:
            return []
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM tdp_links WHERE file_sha256 = ? ORDER BY package_version DESC, id DESC", (sha256,))]

    def packages(self) -> List[Dict[str, Any]]:
        return [self._decode(r) for r in self.db.all("SELECT * FROM tdp_links ORDER BY imported_at DESC, id DESC")]

    def for_record(self, sha256: str) -> List[Dict[str, Any]]:
        """The ``tdp`` block of record.json: which TDP package(s) and sliced variant(s) this exact file is."""
        return [{"package_id": d["package_id"], "package_name": d["package_name"],
                 "package_version": d["package_version"], "package_hash": d["package_hash"],
                 "variant_id": d["variant_id"], "variant_label": d["variant_label"], "parts": d["parts"],
                 "decision_at_import": d["decision"], "sliced_sha256": d["file_sha256"]} for d in self.links(sha256)]
