"""Export and import of the setup (step 6): an extra safeguard and moving to a new machine.

The file is JSON (``printfarm-config``) with printers, racks, settings (with the start rules), users without
passwords, own texts, error codes, approved firmware and power relays. Addresses and serial numbers are in
plain text. Access codes, API keys and relay passwords are encrypted with a passphrase (scrypt + Fernet), and
left out when no phrase is given. Notification recipients are included without address and key.

An export of chosen printers (``printer_ids``) carries only those printers and their connection data, without
their place in a rack or whether they are archived, so they can be moved to another farm: every other part is
empty, and the same import reads it.

Import merges: what exists already is updated, what is new is added, and nothing is deleted. ``preview`` shows
what will happen without changing anything. Existing users are never changed. New users get a random password
that nobody knows, and must get a new password from the administrator.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from cryptography.fernet import Fernet, InvalidToken

from app.backup import SCRYPT, _kdf
from app.i18n import LANGS

FORMAT = "printfarm-config"
FORMAT_VERSION = 1
NOTIFY_PREFIX = "notify."
# applies to this machine, not the setup. Who must log in is never taken from a file: an import must not make
# logging in less strict (security review of the login mode).
# access.vpn_nets: a file from 1.0.21 or earlier may hold a VPN's ranges, which are no longer used.
SKIP_SETTINGS = ("app.version", "access.login_mode", "access.vpn_nets", "remote_access.forced_off")
# A person's own notification target is stored by user id, and users get other ids on another machine: it
# would land on whoever has that id there. Each person sets theirs again after a move.
SKIP_PREFIXES = ("notify.user.", "sessions.reset.")


def _skip_setting(key: Any) -> bool:
    return not key or key in SKIP_SETTINGS or str(key).startswith(SKIP_PREFIXES)
MIN_PHRASE = 10


class SetupError(Exception):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _rows(db: Any, sql: str) -> List[Dict[str, Any]]:
    return [dict(r) for r in db.all(sql)]


def _cols(db: Any, table: str) -> List[str]:
    return [r[1] for r in db.all(f"PRAGMA table_info({table})")]  # noqa: S608 (fast liste)


def _strip_notify(value: str) -> str:
    try:
        d = json.loads(value)
    except ValueError:
        return value
    for k in ("sealed", "url", "token"):
        d.pop(k, None)
    return json.dumps(d)


# --- eksport --------------------------------------------------------------------------------------
PRINTER_ONLY_DROP = ("rack_id", "position", "level", "enabled")  # belongs to this farm, not to the printer


def export(db: Any, box: Any, *, passphrase: Optional[str] = None, app_version: str = "",
           printer_ids: Optional[List[str]] = None) -> Dict[str, Any]:
    if passphrase is not None and len(passphrase) < MIN_PHRASE:
        raise SetupError("setup.err.phrase_short")
    printers = _rows(db, "SELECT * FROM printers ORDER BY name")
    if printer_ids is not None:
        chosen = set(printer_ids)
        printers = [{k: v for k, v in p.items() if k not in PRINTER_ONLY_DROP} for p in printers if p["id"] in chosen]
        if not printers:
            raise SetupError("printers.export_none")
    printers = [{k: v for k, v in p.items() if k not in NOT_IMPORTED} for p in printers]
    relays = _rows(db, "SELECT * FROM power_relays ORDER BY id")
    hidden: Dict[str, Dict[str, Any]] = {"printers": {}, "power": {}}
    for p in printers:
        blob = db.one("SELECT blob FROM printer_secrets WHERE printer_id = ?", (p["id"],))
        if blob and passphrase:
            hidden["printers"][p["id"]] = box.open(blob["blob"])
    for r in relays:
        if r.get("secret") and passphrase:
            hidden["power"][str(r["id"])] = box.open(r["secret"])
        r.pop("secret", None)
    settings = []
    for r in _rows(db, "SELECT key, value FROM settings ORDER BY key"):
        if _skip_setting(r["key"]):
            continue
        if r["key"].startswith(NOTIFY_PREFIX):
            r["value"] = _strip_notify(r["value"])
        settings.append(r)
    out: Dict[str, Any] = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "app_version": app_version, "exported_at": _now(),
        "printers": printers,
        "racks": _rows(db, "SELECT * FROM racks ORDER BY sort"),
        "rack_rows": _rack_rows(db),
        "settings": settings,
        "users": _rows(db, "SELECT username, role, active FROM users ORDER BY username"),
        "translations": [t for t in _rows(db, "SELECT lang, key, text FROM translation_overrides ORDER BY lang, key")
                         if t["lang"] in LANGS],
        "hms_texts": _rows(db, "SELECT code, lang, text FROM hms_texts ORDER BY code, lang"),
        "firmware_approved": _rows(db, "SELECT model, version, by_user, at FROM firmware_approved ORDER BY model"),
        "power_relays": relays,
        "secrets": None,
    }
    if printer_ids is not None:  # the printers alone: every other part is empty
        out.update({k: [] for k in ("racks", "rack_rows", "settings", "users", "translations", "hms_texts",
                                    "firmware_approved", "power_relays")})
        hidden["power"] = {}
    if passphrase:
        salt = os.urandom(16)
        token = Fernet(_kdf(passphrase, salt)).encrypt(json.dumps(hidden).encode("utf-8"))
        out["secrets"] = {"kdf": "scrypt", "salt": base64.b64encode(salt).decode(), **SCRYPT,
                          "data": token.decode("ascii"),
                          "count": len(hidden["printers"]) + len(hidden["power"])}
    return out


def _rack_rows(db: Any) -> List[Dict[str, Any]]:
    """The rows of racks, each with its racks from left to right."""
    out = []
    for r in db.all("SELECT id, name, sort FROM rack_rows ORDER BY sort, name"):
        members = db.all("SELECT rack_id FROM rack_row_members WHERE row_id = ? ORDER BY sort, rack_id", (r["id"],))
        out.append({"name": r["name"], "sort": r["sort"], "racks": [m["rack_id"] for m in members]})
    return out


# --- read and check -----------------------------------------------------------------------------
def parse(raw: bytes) -> Dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SetupError("setup.err.not_json") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise SetupError("setup.err.format")
    if int(data.get("format_version", 0)) > FORMAT_VERSION:
        raise SetupError("setup.err.newer")
    for k in ("printers", "racks", "rack_rows", "settings", "users", "translations", "hms_texts", "firmware_approved",
              "power_relays"):
        if not isinstance(data.get(k, []), list):
            raise SetupError("setup.err.format")
    return data


def open_secrets(data: Dict[str, Any], passphrase: Optional[str]) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    """(status, secrets). Status: none (the file has none), missing (no phrase), wrong or ok."""
    s = data.get("secrets")
    if not s:
        return "none", {"printers": {}, "power": {}}
    if not passphrase:
        return "missing", {"printers": {}, "power": {}}
    try:
        key = _kdf(passphrase, base64.b64decode(s["salt"]))
        hidden = json.loads(Fernet(key).decrypt(s["data"].encode("ascii")))
    except (InvalidToken, KeyError, ValueError):
        return "wrong", {"printers": {}, "power": {}}
    return "ok", {"printers": hidden.get("printers", {}), "power": hidden.get("power", {})}


def _diff(new: Dict[str, Any], old: Optional[Dict[str, Any]], fields: List[str]) -> str:
    if old is None:
        return "new"
    return "changed" if any(k in new and new[k] != old.get(k) for k in fields) else "same"


PRINTER_FIELDS = ["name", "vendor", "model", "transport", "host", "serial", "stale_after_s", "feeder", "rack_id",
                  "position", "level", "short_name", "read_only"]
# Never taken from a file, never written to one: a pinned certificate from a file would let a crafted file make the
# app trust another machine at once (security review 2026-12-10). The pin is learnt at the next connection.
NOT_IMPORTED = ("cert_fingerprint",)
RACK_FIELDS = ["name", "sort", "cols", "require_plate_clear"]
RELAY_FIELDS = ["name", "kind", "host", "channel", "printer_id", "rack_id", "input_id", "cut_on_alarm"]


def match_ids(db: Any, data: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Which racks and printers in the file are the same as here, also with another id: a rack with the same
    name,
        a printer with the same vendor and address (like import-printers). Returns (rack id, printer id) file → here.
    """
    racks = {r["id"]: r["id"] for r in db.all("SELECT id FROM racks")}
    by_name = {r["name"].lower(): r["id"] for r in db.all("SELECT id, name FROM racks")}
    rmap = {}
    for r in data.get("racks", []):
        rid = r.get("id")
        rmap[rid] = racks.get(rid) or by_name.get(str(r.get("name", "")).lower()) or rid
    ids = {r["id"] for r in db.all("SELECT id FROM printers")}
    by_host = {(r["vendor"], r["host"]): r["id"] for r in db.all("SELECT id, vendor, host FROM printers") if r["host"]}
    pmap = {}
    for p in data.get("printers", []):
        pid = p.get("id")
        pmap[pid] = pid if pid in ids else by_host.get((p.get("vendor"), p.get("host")), pid)
    return rmap, pmap


def _mapped(p: Dict[str, Any], rmap: Dict[str, str], pmap: Dict[str, str]) -> Dict[str, Any]:
    q = dict(p)
    if "id" in q and q["id"] in pmap:
        q["id"] = pmap[q["id"]]
    if q.get("rack_id") in rmap:
        q["rack_id"] = rmap[q["rack_id"]]
    if q.get("printer_id") in pmap:
        q["printer_id"] = pmap[q["printer_id"]]
    return q


def _moves(p: Dict[str, Any], before: Optional[Dict[str, Any]]) -> bool:
    """An existing printer whose address (host or port) the file changes, with the same vendor."""
    return (before is not None and "host" in p and p["host"] != before["host"]
            and p.get("vendor", before["vendor"]) == before["vendor"])


def preview(db: Any, data: Dict[str, Any], passphrase: Optional[str] = None) -> Dict[str, Any]:
    """What the import will do, without changing anything."""
    status, hidden = open_secrets(data, passphrase)
    rmap, pmap = match_ids(db, data)
    old_p = {r["id"]: r for r in _rows(db, "SELECT * FROM printers")}
    out: Dict[str, Any] = {"secrets": status, "exported_at": data.get("exported_at"),
                           "app_version": data.get("app_version"), "sections": {}}

    def section(name: str, items: List[Tuple[str, str]]) -> None:
        out["sections"][name] = {k: [n for n, s in items if s == k] for k in ("new", "changed", "same")}

    pr = []
    no_secret = []
    moved = []  # existing printers that get a new address: (name, old, new, code removed)
    for raw in data.get("printers", []):
        p = _mapped(raw, rmap, pmap)
        before = old_p.get(p.get("id"))
        st = _diff(p, before, PRINTER_FIELDS)
        pr.append((p.get("name", p.get("id")), st))
        if _moves(p, before):
            moved.append({"name": p.get("name", p.get("id")), "old": before["host"], "new": p["host"],
                          "code_removed": raw.get("id") not in hidden["printers"]})
        if st == "new" and p.get("transport") != "sim" and raw.get("id") not in hidden["printers"]:
            no_secret.append(p.get("name", p.get("id")))
    section("printers", pr)
    out["printers_without_secret"] = no_secret
    out["printers_moved"] = moved
    old_r = {r["id"]: r for r in _rows(db, "SELECT * FROM racks")}
    section("racks", [(r.get("name", r.get("id")), _diff(r, old_r.get(rmap.get(r.get("id"))), RACK_FIELDS))
                      for r in data.get("racks", [])])
    old_rows = {r["name"].lower(): r for r in _rack_rows(db)}
    rows = []
    for r in data.get("rack_rows", []):
        old = old_rows.get(str(r.get("name", "")).lower())
        racks = [rmap.get(x, x) for x in r.get("racks", [])]
        rows.append((r.get("name", ""), "new" if old is None else
                     ("same" if old["racks"] == racks and old["sort"] == r.get("sort", old["sort"]) else "changed")))
    section("rack_rows", rows)
    old_s = {r["key"]: r["value"] for r in db.all("SELECT key, value FROM settings")}
    section("settings", [(s["key"], "new" if s["key"] not in old_s else
                          ("same" if _setting_value(s, old_s.get(s["key"])) == old_s[s["key"]] else "changed"))
                         for s in _settings_of(data)])
    old_u = {r["username"].lower() for r in db.all("SELECT username FROM users")}
    section("users", [(u["username"], "same" if u["username"].lower() in old_u else "new") for u in data.get("users", [])])
    old_t = {(r["lang"], r["key"]): r["text"] for r in db.all("SELECT lang, key, text FROM translation_overrides")}
    section("translations", [(f'{t["lang"]}:{t["key"]}', "new" if (t["lang"], t["key"]) not in old_t else
                               ("same" if old_t[(t["lang"], t["key"])] == t["text"] else "changed"))
                              for t in data.get("translations", []) if t.get("lang") in LANGS])
    old_h = {(r["code"], r["lang"]): r["text"] for r in db.all("SELECT code, lang, text FROM hms_texts")}
    section("hms_texts", [(f'{h["code"]}:{h["lang"]}', "new" if (h["code"], h["lang"]) not in old_h else
                           ("same" if old_h[(h["code"], h["lang"])] == h["text"] else "changed"))
                          for h in data.get("hms_texts", [])])
    old_f = {r["model"]: r["version"] for r in db.all("SELECT model, version FROM firmware_approved")}
    section("firmware_approved", [(f'{f["model"]} {f["version"]}', "new" if f["model"] not in old_f else
                                   ("same" if old_f[f["model"]] == f["version"] else "changed"))
                                  for f in data.get("firmware_approved", [])])
    old_rl = {r["id"]: r for r in _rows(db, "SELECT * FROM power_relays")}
    relays, out["relays_skipped"] = _relays(data)
    section("power_relays", [(r.get("name", str(r.get("id"))), _diff(_mapped(r, rmap, pmap), old_rl.get(r.get("id")),
                                                                     RELAY_FIELDS)) for r in relays])
    # A relay moved to another address loses its stored password unless the file brings one, as a printer does.
    out["relays_moved"] = [
        {"name": r.get("name", str(r.get("id"))), "old": old_rl[r["id"]]["host"], "new": r["host"],
         "code_removed": str(r["id"]) not in hidden["power"]}
        for r in relays
        if r["id"] in old_rl and "host" in r and r["host"] != old_rl[r["id"]]["host"]]
    return out


def _relay_id(value: Any) -> Optional[int]:
    """A relay's id as the INTEGER key it is: 1 and "1" are the same relay (SQLite would update relay 1 for both,
    so every lookup must use the same value). Anything else (a bool, a fraction, "a1") is not an id."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        return int(value.strip())  # isdigit() alone is True for "²", which int() refuses
    return None


def _relays(data: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """The file's power relays with their ids normalised, and the names of rows skipped for an id that is not one."""
    good, skipped = [], []
    for r in data.get("power_relays", []):
        rid = _relay_id(r.get("id"))
        if rid is None:
            skipped.append(str(r.get("name") or r.get("id")))
        else:
            good.append({**r, "id": rid})
    return good, skipped


def _older_than(version: Any, than: str) -> bool:
    """True when ``version`` ("1.0.15", "1.0.15+abc") is before ``than``; False when it cannot be read."""
    def parts(v: str) -> Tuple[int, ...]:
        return tuple(int(x) for x in v.split("+")[0].strip().split("."))
    try:
        return parts(str(version)) < parts(than)
    except ValueError:
        return False


def _settings_of(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The settings the import stores. A file from before 1.0.16 has no ``feature.*`` row for what was on by
    default then (Statistics, Stock, Feedback; Notifications and Texts were not features yet), so the old default
    is added for each feature the file says nothing about, as an upgraded installation keeps it (quality review
    2026-12-09, M1). Without this, a fresh installation would switch them all off, and imported notification
    targets would go silent."""
    from app.features import DEFAULTS_KEY, DEFAULTS_VERSION, REGISTRY, key_of
    rows = [s for s in data.get("settings", []) if not _skip_setting(s.get("key"))
            # An import may close access from outside, never open it (farm-46).
            and not (s.get("key") == "remote_access" and s.get("value") != "off")]
    keys = {s["key"] for s in rows}
    rows = _quiet_receivers(rows, keys, data.get("app_version"))
    if not rows or (DEFAULTS_KEY in keys and not _older_than(data.get("app_version"), DEFAULTS_VERSION)):
        return rows  # the printers alone, or a file from 1.0.16 on: it says what it had
    for f in REGISTRY:
        key, on, off = key_of(f.name)
        if key not in keys:
            rows.append({"key": key, "value": on if f.before else off})
    return rows


def _quiet_receivers(rows: List[Dict[str, Any]], keys: Any, version: Any) -> List[Dict[str, Any]]:
    """A file from a farm that had Notifications off, from when it was a feature, switches its receivers off, as
    ``retire_notify_feature`` does at the start of an upgraded farm: they are stored with ``enabled`` false, so an
    import never starts sending (quality review 2026-12-18, Low 2). Off is a ``feature.notify`` of "0", or none in a
    file from 1.0.16 on; a file made after the change (``features.notify_retired``) says itself what is on."""
    from app.domain.notify import NOT_A_FEATURE_KEY
    from app.features import DEFAULTS_KEY, DEFAULTS_VERSION
    if NOT_A_FEATURE_KEY in keys:
        return rows
    flag = next((s.get("value") for s in rows if s.get("key") == "feature.notify"), None)
    was_off = flag == "0" if flag is not None else (DEFAULTS_KEY in keys and not _older_than(version, DEFAULTS_VERSION))
    if not was_off:
        return rows
    out = []
    for s in rows:
        if str(s.get("key", "")).startswith(NOTIFY_PREFIX):
            try:
                d = json.loads(s["value"])
            except (ValueError, TypeError):
                d = None
            if isinstance(d, dict) and d.get("enabled", True):
                s = {**s, "value": json.dumps({**d, "enabled": False})}
        out.append(s)
    return out


def _setting_value(s: Dict[str, Any], old: Optional[str]) -> str:
    """The value that is stored: for notification recipients the address and key on this machine are kept."""
    if not s["key"].startswith(NOTIFY_PREFIX) or old is None:
        return s["value"]
    try:
        new, prev = json.loads(s["value"]), json.loads(old)
    except ValueError:
        return s["value"]
    for k in ("sealed", "url", "token"):
        if k in prev:
            new[k] = prev[k]
    return json.dumps(new)


# --- import ---------------------------------------------------------------------------------------
def apply(db: Any, box: Any, data: Dict[str, Any], *, passphrase: Optional[str] = None, user: str = "") -> Dict[str, Any]:
    """Merge the setup into the database (one transaction). Returns the preview of what was done and
        which printers were changed (``printer_ids``), so the app can connect them again.
    """
    from argon2 import PasswordHasher

    summary = preview(db, data, passphrase)
    if summary["secrets"] == "wrong":
        raise SetupError("setup.err.phrase_wrong")
    _, hidden = open_secrets(data, passphrase)
    rmap, pmap = match_ids(db, data)
    now = _now()
    touched: List[str] = []
    pcols = set(_cols(db, "printers"))
    rcols = set(_cols(db, "racks"))
    lcols = set(_cols(db, "power_relays"))
    with db._lock:
        db.execute("BEGIN")
        try:
            for r in data.get("racks", []):
                row = {k: v for k, v in r.items() if k in rcols}
                row["id"] = rmap.get(row.get("id"), row.get("id"))
                row.setdefault("created_at", now)
                row["updated_at"] = now
                _upsert(db, "racks", "id", row)
            for n, r in enumerate(data.get("rack_rows", [])):
                name = " ".join(str(r.get("name", "")).split())
                if not name:
                    continue
                db.execute("INSERT INTO rack_rows (id, name, sort, created_at, updated_at) VALUES (?,?,?,?,?) "
                           "ON CONFLICT(name) DO UPDATE SET sort = excluded.sort, updated_at = excluded.updated_at",
                           ("row-" + os.urandom(4).hex(), name, int(r.get("sort", n)), now, now))
                row_id = db.one("SELECT id FROM rack_rows WHERE name = ?", (name,))["id"]
                db.execute("DELETE FROM rack_row_members WHERE row_id = ?", (row_id,))
                for m, rack in enumerate(r.get("racks", [])):
                    db.execute("INSERT INTO rack_row_members (rack_id, row_id, sort) VALUES (?,?,?) "
                               "ON CONFLICT(rack_id) DO UPDATE SET row_id = excluded.row_id, sort = excluded.sort",
                               (str(rmap.get(rack, rack)), row_id, m))
            old_p = {r["id"]: r for r in _rows(db, "SELECT * FROM printers")}
            for p in data.get("printers", []):
                secret = hidden["printers"].get(p.get("id"))
                row = {k: v for k, v in _mapped(p, rmap, pmap).items() if k in pcols and k not in NOT_IMPORTED}
                pid = row.get("id")
                if not pid:
                    continue
                if pid in old_p:
                    if old_p[pid]["vendor"] != row.get("vendor", old_p[pid]["vendor"]):
                        continue  # the vendor cannot be changed (the same rule as the form)
                    upd = {k: row[k] for k in PRINTER_FIELDS if k in row and k != "vendor"}
                    changed = any(upd.get(k) != old_p[pid].get(k) for k in upd)
                    moves = _moves(row, old_p[pid])
                    if moves:
                        # The same rule as PrinterRepo.update: a new address keeps neither the pinned certificate
                        # nor, unless the file brings one, the stored code; it is recorded with both addresses.
                        upd["cert_fingerprint"] = None
                        if secret is None:
                            db.execute("DELETE FROM printer_secrets WHERE printer_id = ?", (pid,))
                        db.execute("INSERT INTO audit_log (at, actor, action, target, detail) VALUES (?,?,?,?,?)",
                                   (now, user or None, "printer_address_changed", pid,
                                    f"{old_p[pid]['host']} -> {row['host']}"
                                    + ("; stored code removed" if secret is None else "") + "; setup import"))
                    upd["updated_at"] = now
                    sets = ", ".join(f"{k} = ?" for k in upd)
                    db.execute(f"UPDATE printers SET {sets} WHERE id = ?", (*upd.values(), pid))  # noqa: S608
                else:
                    row.setdefault("created_at", now)
                    row["updated_at"] = now
                    if row.get("transport") != "sim" and secret is None:
                        row["enabled"] = 0  # without an access code it cannot be connected yet
                    cols = ", ".join(row)
                    db.execute(f"INSERT INTO printers ({cols}) VALUES ({', '.join('?' * len(row))})",  # noqa: S608
                               tuple(row.values()))
                    changed = True
                if secret is not None:
                    db.execute("INSERT INTO printer_secrets (printer_id, blob) VALUES (?, ?) "
                               "ON CONFLICT(printer_id) DO UPDATE SET blob = excluded.blob", (pid, box.seal(secret)))
                    changed = True
                if changed:
                    touched.append(pid)
            old_s = {r["key"]: r["value"] for r in db.all("SELECT key, value FROM settings")}
            for s in _settings_of(data):
                key = s["key"]
                db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                           "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                           "updated_by = excluded.updated_by", (key, _setting_value(s, old_s.get(key)), now, user))
            ph = PasswordHasher()
            existing = {r["username"].lower() for r in db.all("SELECT username FROM users")}
            for u in data.get("users", []):
                name = str(u.get("username", "")).strip()
                if not name or name.lower() in existing or u.get("role") not in ("viewer", "operator", "admin"):
                    continue
                # Nobody knows this password: the administrator sets a new one under Users.
                db.execute("INSERT INTO users (username, pw_hash, role, active, created_at) VALUES (?,?,?,?,?)",
                           (name, ph.hash(secrets.token_urlsafe(32)), u["role"], 1 if u.get("active", 1) else 0, now))
            for t in data.get("translations", []):
                if t.get("lang") not in LANGS:  # e.g. Norwegian, dropped 2026-12-18
                    continue
                db.execute("INSERT INTO translation_overrides (lang, key, text, updated_at, updated_by) VALUES (?,?,?,?,?) "
                           "ON CONFLICT(lang, key) DO UPDATE SET text = excluded.text, updated_at = excluded.updated_at, "
                           "updated_by = excluded.updated_by", (t["lang"], t["key"], t["text"], now, user))
            for h in data.get("hms_texts", []):
                db.execute("INSERT INTO hms_texts (code, lang, text) VALUES (?,?,?) "
                           "ON CONFLICT(code, lang) DO UPDATE SET text = excluded.text", (h["code"], h["lang"], h["text"]))
            for f in data.get("firmware_approved", []):
                db.execute("INSERT INTO firmware_approved (model, version, by_user, at) VALUES (?,?,?,?) "
                           "ON CONFLICT(model) DO UPDATE SET version = excluded.version, by_user = excluded.by_user, "
                           "at = excluded.at", (f["model"], f["version"], f.get("by_user") or user, f.get("at") or now))
            old_rl = {r["id"]: r for r in _rows(db, "SELECT id, host FROM power_relays")}
            for r in _relays(data)[0]:  # an id that is not a number is skipped (the check names it)
                row = {k: v for k, v in _mapped(r, rmap, pmap).items() if k in lcols and k != "secret"}
                if "id" not in row:
                    continue
                row.setdefault("created_at", now)
                sec = hidden["power"].get(str(row["id"]))
                if sec is not None:
                    row["secret"] = box.seal(sec)
                before = old_rl.get(row["id"])
                if before is not None and "host" in row and row["host"] != before["host"]:
                    # The smart plug's password does not follow it to another address (security review 2026-12-10).
                    if sec is None:
                        row["secret"] = None
                    db.execute("INSERT INTO audit_log (at, actor, action, target, detail) VALUES (?,?,?,?,?)",
                               (now, user or None, "relay_address_changed", str(row["id"]),
                                f"{before['host']} -> {row['host']}"
                                + ("; stored password removed" if sec is None else "") + "; setup import"))
                _upsert(db, "power_relays", "id", row)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    summary["printer_ids"] = touched
    return summary


def _upsert(db: Any, table: str, key: str, row: Dict[str, Any]) -> None:
    cols = list(row)
    upd = ", ".join(f"{c} = excluded.{c}" for c in cols if c not in (key, "created_at"))
    db.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "  # noqa: S608
               f"ON CONFLICT({key}) DO UPDATE SET {upd}", tuple(row.values()))
