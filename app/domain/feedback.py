"""Feedback and bug reports from the users (roadmap: before the user beta, item 3).

The app is without WAN, so the reports are stored locally and exported as one ZIP file (JSON and screenshots)
that the operator takes to the developers.

What is attached automatically was chosen by the operator (2026-11-24):
- page, app version and browser (screen size, theme, language)
- printers on the page: name, model, state, progress and error codes. No addresses, serial numbers or codes.
- the latest 20 warnings and errors from the log
- a screenshot of the page, made locally in the browser (html2canvas)

Connection data must never be included (docs/requirements.md). Client data is limited to known fields and lengths.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from app.auth import now_iso

KINDS = ("bug", "idea", "other")  # old beta test answers have kind = "test" and are still shown
RECEIPTS = ("received", "self")  # received by the developers, or exported by the user themselves
KEEP_KEY = "feedback.keep_days"
ENABLED_KEY = "feedback.enabled"
ISSUES_URL = "https://github.com/graabror/printfarm/issues"
DEFAULT_KEEP_DAYS = 30
MAX_TEXT = 4000
MAX_SCREENSHOT = 4 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CLIENT_KEYS = {"width": int, "height": int, "theme": str, "lang": str, "browser": str, "view": str}


def clean_client(raw: Any) -> Dict[str, Any]:
    """Only known fields with limited length. The browser can send anything."""
    out: Dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for k, typ in CLIENT_KEYS.items():
        v = raw.get(k)
        if typ is int and isinstance(v, (int, float)) and 0 <= v < 100000:
            out[k] = int(v)
        elif typ is str and isinstance(v, str):
            out[k] = v[:200]
    return out


class FeedbackStore:
    def __init__(self, db: Any, folder: Path) -> None:
        self.db = db
        self.folder = folder
        # One state after export (operator 2026-12-09): exporting marks a report done. Reports that 1.0.13 and
        # earlier left as "exported" become done here, also those from a restored older backup.
        self.db.execute("UPDATE feedback SET status = 'done' WHERE status = 'exported'")

    def add(self, *, kind: str, text: str, page: str, app_version: str, client: Dict[str, Any],
            printers: List[Dict[str, Any]], app_errors: List[Dict[str, Any]], created_by: str,
            screenshot: Optional[bytes] = None) -> int:
        kind = kind if kind in KINDS else "other"
        text = text.strip()[:MAX_TEXT]
        cur = self.db.execute(
            "INSERT INTO feedback (at, kind, text, page, app_version, client, printers, app_errors, created_by) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (now_iso(), kind, text, page[:300], app_version, json.dumps(client, ensure_ascii=False),
             json.dumps(printers, ensure_ascii=False), json.dumps(app_errors, ensure_ascii=False), created_by[:80]))
        fid = int(cur.lastrowid)
        if screenshot and screenshot.startswith(PNG_MAGIC) and len(screenshot) <= MAX_SCREENSHOT:
            self.folder.mkdir(parents=True, exist_ok=True)
            name = f"feedback-{fid}.png"
            (self.folder / name).write_bytes(screenshot)
            self.db.execute("UPDATE feedback SET screenshot = ? WHERE id = ?", (name, fid))
        return fid

    def get(self, fid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM feedback WHERE id = ?", (fid,))
        return self._decode(r) if r else None

    def mine(self, who: str, since: Optional[str] = None) -> List[Dict[str, Any]]:
        """What a user (or device, when login is off) has sent, newest first. ``since``: the user's creation
        time, so a new user with a deleted user's name does not get that user's reports.
        """
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM feedback WHERE created_by = ? AND at >= ? ORDER BY id DESC", (who[:80], since or ""))]

    def keep_days(self) -> int:
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (KEEP_KEY,))
        try:
            return max(1, min(3650, int(r["value"]))) if r else DEFAULT_KEEP_DAYS
        except (TypeError, ValueError):
            return DEFAULT_KEEP_DAYS

    def enabled(self) -> bool:
        """Whether the Feedback button is shown and reports are taken. Off in a new installation (operator
        2026-12-09); an installation from before 1.0.16 keeps what it had (app/features.py). Reports never leave the
        installation by themselves, and are exported as a ZIP file that can be carried on a USB stick.
        """
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (ENABLED_KEY,))
        return r is not None and r["value"] == "on"

    def set_enabled(self, on: bool, user: str) -> None:
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (ENABLED_KEY, "on" if on else "off", now_iso(), user))

    def set_keep_days(self, days: int, user: str) -> None:
        days = max(1, min(3650, int(days)))
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (KEEP_KEY, str(days), now_iso(), user))

    def purge(self, now: Optional[str] = None) -> int:
        """Deletes done reports (and the images) ``keep_days`` days after they were exported. Reports never exported,
        and reports opened again after the export, are never deleted.
        """
        from datetime import datetime, timedelta, timezone
        cutoff = (datetime.fromisoformat(now) if now else datetime.now(timezone.utc)) - timedelta(days=self.keep_days())
        rows = self.db.all("SELECT id, screenshot FROM feedback WHERE status = 'done' AND exported_at IS NOT NULL "
                           "AND exported_at < ?",
                           (cutoff.isoformat(timespec="seconds"),))
        for r in rows:
            if r["screenshot"]:
                (self.folder / r["screenshot"]).unlink(missing_ok=True)
            self.db.execute("DELETE FROM feedback WHERE id = ?", (r["id"],))
        return len(rows)

    def list(self, status: str = "") -> List[Dict[str, Any]]:
        if status in ("new", "done"):
            rows = self.db.all("SELECT * FROM feedback WHERE status = ? ORDER BY id DESC", (status,))
        else:
            rows = self.db.all("SELECT * FROM feedback ORDER BY id DESC")
        return [self._decode(r) for r in rows]

    def counts(self) -> Dict[str, int]:
        out = {"new": 0, "done": 0}
        for r in self.db.all("SELECT status, COUNT(*) AS n FROM feedback GROUP BY status"):
            out[r["status"]] = out.get(r["status"], 0) + r["n"]
        return out

    def mark_done(self, fid: int, user: str, done: bool = True) -> None:
        if done:
            self.db.execute("UPDATE feedback SET status = 'done', done_by = ? WHERE id = ?", (user, fid))
        else:
            # Opened again: no longer exported, so marking it done later never starts the deletion from an old
            # export (quality review L2); a new export starts the days again.
            self.db.execute("UPDATE feedback SET status = 'new', done_by = NULL, exported_at = NULL WHERE id = ?",
                            (fid,))

    def screenshot_path(self, fid: int) -> Optional[Path]:
        f = self.get(fid)
        if not f or not f.get("screenshot"):
            return None
        p = self.folder / f["screenshot"]
        return p if p.is_file() else None

    def export_zip(self, ids: Iterable[int], app_version: str, receipt: str = "received") -> bytes:
        """ZIP with ``feedback.json`` and ``screenshots/feedback-N.png``.

        ``received`` (the administrator's export, or the developers' fetch): the reports become done, and the days
        before they are deleted count from now (operator 2026-12-09: exported and done are one state).
        ``self`` (a user's own export under My feedback): only a copy for the user. The receipt says "Exported by
        you", and the reports stay as they were for the administrator, new ones new (operator 2026-12-09).
        "Received" is never overwritten by a later export of one's own.
        """
        items = [f for f in (self.get(i) for i in ids) if f]
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            doc = {"exported_at": now_iso(), "app_version": app_version, "count": len(items), "reports": []}
            for f in items:
                entry = {k: f.get(k) for k in ("id", "at", "kind", "text", "page", "app_version", "client", "printers",
                                               "app_errors", "created_by", "status", "test_id", "result",
                                               "receipt")}
                p = self.folder / f["screenshot"] if f.get("screenshot") else None
                if p is not None and p.is_file():
                    entry["screenshot"] = f"screenshots/{f['screenshot']}"
                    z.write(p, entry["screenshot"])
                doc["reports"].append(entry)
            z.writestr("feedback.json", json.dumps(doc, ensure_ascii=False, indent=1))
        now = now_iso()
        for f in items:
            if receipt == "self":
                self.db.execute("UPDATE feedback SET receipt = COALESCE(receipt, 'self') WHERE id = ?", (f["id"],))
            else:
                self.db.execute("UPDATE feedback SET exported_at = ?, status = 'done', receipt = 'received' "
                                "WHERE id = ?", (now, f["id"]))
        return buf.getvalue()

    @staticmethod
    def _decode(r: Any) -> Dict[str, Any]:
        d = dict(r)
        for k in ("client", "printers", "app_errors"):
            try:
                d[k] = json.loads(d[k]) if d.get(k) else ([] if k != "client" else {})
            except ValueError:
                d[k] = [] if k != "client" else {}
        return d
