"""Command line for operation.

    python -m app.cli create-admin [--username NAME]
    python -m app.cli has-admin                      # exit 0 if an active administrator exists
    python -m app.cli setup-code                     # the one-time code for making the first administrator in the browser
    python -m app.cli reset-password --username NAME
    python -m app.cli import-printers secrets/printers.local.json [--password-alt]
    python -m app.cli import-printers printers.xlsx|printers.csv [--dry-run]   (the template from Settings › Printers)
    python -m app.cli feedback-export [--all] [--out FILE|-]
    python -m app.cli update-verify PACKAGE      (used by the update helper)
    python -m app.cli slicer-busy                (used by the update helper: exit 0 when no slicing runs, 3 when one does)
    python -m app.cli slicer-check --arch A [FILE]   (used by the update helper: the pinned slicer, and is FILE it?)

Passwords are read from the terminal (not shown) or from PRINTFARM_ADMIN_PASSWORD for automation.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.auth import AuthError, AuthService
from app.config import load_settings
from app.db import Database
from app.printers import PrinterInput, PrinterRepo, ValidationError
from app.secretbox import SecretBox, load_or_create_key


def _password() -> str:
    env = os.environ.get("PRINTFARM_ADMIN_PASSWORD")
    if env:
        return env
    pw = getpass.getpass("Password (at least 10 characters): ")
    if pw != getpass.getpass("Repeat the password: "):
        raise AuthError("The passwords do not match.")
    return pw


def _open_db(settings) -> Database:
    """Like the app: refuses a newer database and takes a backup before migrating (app/upgrade.py)."""
    from app import build_id, upgrade
    try:
        upgrade.prepare(settings.data_dir, settings.db_path, settings.key_file, build_id())
    except upgrade.SchemaTooNew as exc:
        raise SystemExit(str(exc)) from None
    return Database(settings.db_path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="printfarm")
    sub = parser.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("create-admin", help="Create an administrator")
    c.add_argument("--username", default="admin")
    sub.add_parser("has-admin", help="Exit 0 if there is an active administrator, 1 if not (used by the installers)")
    sub.add_parser("setup-code", help="Print the one-time code that lets a browser make the first administrator "
                                      "(only while there is none)")
    r = sub.add_parser("reset-password", help="Set a new password and log out all sessions of the user")
    r.add_argument("--username", required=True)
    i = sub.add_parser("import-printers", help="Register or update printers from a local JSON file (never in Git), "
                                               "or from the template (.xlsx or .csv)")
    i.add_argument("path")
    i.add_argument("--password-alt", action="store_true", help="Use _password_alt for Prusa (troubleshooting)")
    i.add_argument("--dry-run", action="store_true", help="Template only: show what would happen, save nothing")
    b = sub.add_parser("backup", help="Take a backup (everything by default) to data/backups")
    b.add_argument("--no-history", action="store_true", help="Without jobs, log and feedback")
    b.add_argument("--no-files", action="store_true", help="Without the file archive")
    b.add_argument("--with-key", action="store_true", help="Include the key, encrypted with a passphrase (asked for)")
    rs = sub.add_parser("restore", help="Restore from a backup. The app must be stopped")
    rs.add_argument("path")
    rs.add_argument("--yes", action="store_true", help="Do not ask before the data is replaced")
    sc = sub.add_parser("backup-scan", help="List printfarm backups in a folder, newest first (used by the USB installer)")
    sc.add_argument("folder")
    ex = sub.add_parser("export-config", help="Export the setup to JSON (secrets only with a passphrase)")
    ex.add_argument("path")
    ex.add_argument("--with-secrets", action="store_true", help="Include access codes, encrypted with a passphrase (asked for)")
    ex.add_argument("--printers", help="Only these printers (ids, comma-separated), without rack places or anything else")
    im = sub.add_parser("import-config", help="Show and merge a setup from JSON. The app should be stopped")
    im.add_argument("path")
    im.add_argument("--yes", action="store_true", help="Do not ask before the setup is merged")
    fe = sub.add_parser("feedback-export", help="Export feedback and beta test answers as ZIP (without connection data)")
    fe.add_argument("--all", action="store_true", help="All, not only new ones")
    fe.add_argument("--out", default="-", help="File, or - for standard output (for ssh). Default: -")
    uv = sub.add_parser("update-verify", help="Check an update package (signature, checksum, setup and version)")
    uv.add_argument("path", nargs="?", help="the package, or leave out with --request")
    uv.add_argument("--request", action="store_true",
                    help="Check the approved request (updates/approved/request.json) and print shell variables")
    sub.add_parser("slicer-busy", help="Exit 0 when no slice job is with the slicer, 3 when one is (update helper)")
    sk = sub.add_parser("slicer-check", help="Print the slicer this version belongs with, and check a docker save file "
                                             "against it (update helper)")
    sk.add_argument("--arch", required=True, choices=("amd64", "arm64"))
    sk.add_argument("path", nargs="?")
    args = parser.parse_args(argv)

    if args.cmd == "slicer-busy":
        return slicer_busy()
    if args.cmd == "slicer-check":
        return slicer_check(args.arch, Path(args.path) if args.path else None)

    if args.cmd == "update-verify":
        if args.request:
            return update_request()
        if not args.path:
            parser.error("update-verify needs PACKAGE or --request")
        return update_verify(Path(args.path))

    if args.cmd == "feedback-export":
        return feedback_cli(args)

    if args.cmd in ("export-config", "import-config"):
        return config_cli(args)

    if args.cmd == "backup-scan":
        return backup_scan(Path(args.folder))

    if args.cmd in ("backup", "restore"):
        return backup_cli(args)

    if args.cmd == "import-printers":
        if Path(args.path).suffix.lower() in (".xlsx", ".csv"):
            return import_printer_template(Path(args.path), args.dry_run)
        return import_printers(Path(args.path), args.password_alt)

    settings = load_settings()
    auth = AuthService(_open_db(settings), settings.session_ttl_s)
    if args.cmd == "has-admin":
        n = auth.active_admins()
        print("yes" if n else "no")
        return 0 if n else 1
    if args.cmd == "setup-code":
        from app import setup_code
        code = setup_code.current(settings.data_dir, auth.active_admins() == 0)
        if code is None:
            print("There is an administrator already: log in with that user. A lost password is reset with "
                  "\"printfarm reset-password --username NAME\".")
            return 1
        print(f"Setup code: {setup_code.show(code)}")
        print("Open printfarm in a browser, choose \"Log in\", and make the first administrator with this code. "
              "It works once.")
        return 0
    try:
        if args.cmd == "create-admin":
            u = auth.create_user(args.username, _password(), "admin")
            auth.audit("cli", "user_created", u.username, "admin")
            print(f"Administrator \"{u.username}\" created.")
        else:
            auth.set_password(args.username, _password())
            auth.audit("cli", "password_reset", args.username)
            print(f"New password set for \"{args.username}\".")
    except AuthError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


def slicer_busy() -> int:
    """Is a slice job with the slicer now (sent, or slicing)? Read only, so it can run beside the app."""
    import sqlite3
    settings = load_settings()
    try:
        con = sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True, timeout=10)
        try:
            n = con.execute("SELECT COUNT(*) FROM slice_jobs WHERE state IN ('sent','slicing')").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    print(f"BUSY={n}")
    return 3 if n else 0


def slicer_check(arch: str, path: Optional[Path]) -> int:
    """``SLICER_VERSION=`` and ``SLICER_IMAGE_ID=`` for ``arch`` from this version's pin, and, with a file,
    whether that file is exactly that slicer image. The helper runs this from the new app image, without a network.
    """
    from app import i18n, slicer_update
    want = slicer_update.pin()
    image_id = ((want or {}).get("images") or {}).get(arch)
    if not want or not image_id:
        print("Error: no slicer pin for this processor", file=sys.stderr)
        return 1
    if path is not None:
        try:
            slicer_update.check_tar(path, want["version"], image_id)
        except slicer_update.SlicerTarError as exc:
            print(f"Error: {i18n.Translator().text(exc.msg, 'en')}", file=sys.stderr)
            return 1
    print(f"SLICER_VERSION={want['version']}")
    print(f"SLICER_IMAGE_ID={image_id}")
    return 0


def update_verify(path: Path) -> int:
    """Prints ``release.json`` (without the changelog) as JSON on standard output if the package can be installed here.
    The helper only trusts this answer from the version that is already installed."""
    from app import i18n, updates
    tr = i18n.Translator()
    try:
        info = updates.inspect(path)
    except updates.UpdateError as exc:
        print(f"Error: {tr.text(exc.msg, 'en')}", file=sys.stderr)
        return 2
    why = updates.fits(info)
    if why is not None:
        print(f"Error: {tr.text(why, 'en')}", file=sys.stderr)
        return 3
    info.pop("changelog", None)
    print(json.dumps(info, ensure_ascii=False))
    return 0


def update_request() -> int:
    """For the helper: checks the package in the approved request and prints ``NAME=value`` lines the shell
    can read (FILE, BACKUP, VERSION, TAG, KIND, ARCH, PAYLOAD). The values are checked against a narrow
    character set, so they cannot contain shell code. Paths are relative to the data folder."""
    import re
    from app import i18n, updates
    settings = load_settings()
    store = updates.UpdateStore(Path(settings.db_path).parent)
    req = store.request()
    tr = i18n.Translator()
    if not req:
        print("Error: no approved update is waiting.", file=sys.stderr)
        return 1
    name = Path(str(req.get("file", ""))).name
    if not updates.BUNDLE.match(name) or str(req.get("file")) != f"staged/{name}":
        print("Error: invalid request.", file=sys.stderr)
        return 2
    try:
        info = updates.inspect(store.staged / name)
    except updates.UpdateError as exc:
        print(f"Error: {tr.text(exc.msg, 'en')}", file=sys.stderr)
        return 2
    why = updates.fits(info)
    if why is not None:
        print(f"Error: {tr.text(why, 'en')}", file=sys.stderr)
        return updates.NOT_NEWER if why.key == "update.why.older" else 3
    payload = info.get("image") if info["kind"] == "docker" else info.get("deb")
    backup = str(req.get("backup") or "")
    out = {"FILE": f"updates/staged/{name}", "BACKUP": backup, "VERSION": info["version"],
           "TAG": info.get("tag") or "", "KIND": info["kind"], "ARCH": info["arch"], "PAYLOAD": payload or ""}
    safe = re.compile(r"^[A-Za-z0-9._+~/-]*$")
    if not all(safe.match(v) and ".." not in v for v in out.values()) or not out["PAYLOAD"] \
            or out["PAYLOAD"] not in info["files"] or (info["kind"] == "docker" and not out["TAG"]):
        print("Error: invalid values in the package.", file=sys.stderr)
        return 2
    for k, v in out.items():
        print(f"{k}={v}")
    return 0


def feedback_cli(args) -> int:
    """The same ZIP as "Export" under Settings → Feedback. The reports are marked done (exported).

    Used over ssh from the development machine (scripts/fetch_feedback.py), so the ZIP goes to standard
    output and messages to standard error."""
    from app import build_id
    from app.domain.feedback import FeedbackStore

    settings = load_settings()
    db = _open_db(settings)
    store = FeedbackStore(db, Path(settings.db_path).parent / "feedback")
    items = store.list("" if args.all else "new")
    data = store.export_zip([f["id"] for f in items], build_id())
    if args.out == "-":
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    else:
        Path(args.out).write_bytes(data)
    print(f"{len(items)} feedback reports exported.", file=sys.stderr)
    return 0


def backup_cli(args) -> int:
    """Backup and restore from the server (app/backup.py). The passphrase is read without echo."""
    from app import build_id
    from app.backup import BackupError, Backups, apply_pending

    settings = load_settings()
    b = Backups(settings.data_dir, settings.db_path, settings.key_file, build_id())
    try:
        if args.cmd == "backup":
            sections = ["settings"] + (["history"] if not args.no_history else []) + (["files"] if not args.no_files else [])
            phrase = None
            if args.with_key:
                phrase = getpass.getpass("Passphrase for the key (at least 10 characters): ")
                if len(phrase) < 10 or phrase != getpass.getpass("Repeat the passphrase: "):
                    print("Error: the passphrase is too short or does not match.", file=sys.stderr)
                    return 1
            path = b.create(sections, passphrase=phrase, kind="manual")
            print(f"Backup: {path}")
            return 0
        path = Path(args.path)
        info = b.inspect(path, None) if not _needs_key(path) else b.inspect(path, getpass.getpass("Passphrase: "))
        print(f"Backup from {info.get('created_at')} ({', '.join(info.get('sections', []))}), "
              f"{info['counts'].get('printers', 0)} printers, {info['counts'].get('jobs', 0)} jobs.")
        if info.get("secrets_ok") is False and not info.get("key_included"):
            print("Warning: the printer access codes cannot be read with the key on this machine. They must be entered again.")
        if not args.yes and input("Replace all data with this backup? Type \"yes\": ").strip().lower() != "yes":
            print("Cancelled. Nothing has been changed.")
            return 1
        phrase = getpass.getpass("Passphrase again: ") if info.get("key_included") else None
        safety = b.stage(path, phrase)
        apply_pending(settings.data_dir, settings.db_path, settings.key_file)
        print(f"Restored. Backup of the data before the restore: {safety}" if safety
              else "Restored to a new installation (there was no data to back up).")
        return 0
    except BackupError as exc:
        from app import i18n
        key = str(exc)
        text = i18n.Translator().t(key, "en") if key.startswith("backup.err.") else key
        print(f"Error: {text}", file=sys.stderr)
        return 1


def config_cli(args) -> int:
    """Export and import of the setup (app/setup_io.py). Import takes a backup first."""
    from app import build_id, i18n
    from app import setup_io
    from app.backup import Backups

    settings = load_settings()
    db = _open_db(settings)
    box = SecretBox(load_or_create_key(settings.key_file))
    try:
        if args.cmd == "export-config":
            only = [x.strip() for x in args.printers.split(",") if x.strip()] if args.printers is not None else None
            if only is not None:
                known = {r["id"] for r in db.all("SELECT id FROM printers")}
                unknown = [x for x in only if x not in known]
                if not only or unknown:
                    print("Error: no printer with the id " + (", ".join(unknown) or repr(args.printers))
                          + ". Nothing was exported.", file=sys.stderr)
                    return 1
            phrase = None
            if args.with_secrets:
                phrase = getpass.getpass("Passphrase for the secrets (at least 10 characters): ")
                if phrase != getpass.getpass("Repeat the passphrase: "):
                    print("Error: the passphrases do not match.", file=sys.stderr)
                    return 1
            data =setup_io.export(db, box, passphrase=phrase, app_version=build_id(), printer_ids=only)
            Path(args.path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            Path(args.path).chmod(0o600)
            print(f"Setup exported: {len(data['printers'])} printers, {len(data['racks'])} racks, "
                  f"{len(data['users'])} users" + (", with encrypted secrets." if phrase else ", without secrets."))
            return 0
        data = setup_io.parse(Path(args.path).read_bytes())
        phrase = getpass.getpass("Passphrase (empty if none): ") or None if data.get("secrets") else None
        info = setup_io.preview(db, data, phrase)
        if info["secrets"] == "wrong":
            print("Error: the passphrase is wrong.", file=sys.stderr)
            return 1
        for name, sec in info["sections"].items():
            print(f"{name}: {len(sec['new'])} new, {len(sec['changed'])} changed, {len(sec['same'])} the same")
        if info["printers_without_secret"]:
            print("Without access code (will be disabled): " + ", ".join(info["printers_without_secret"]))
        if info.get("relays_skipped"):
            print("Power relays skipped (their id is not a number): " + ", ".join(info["relays_skipped"]))
        for m in info.get("printers_moved", []) + info.get("relays_moved", []):
            print(f"{m['name']}: new address {m['old']} -> {m['new']}"
                  + ("; the stored code is removed (none in the file)" if m["code_removed"] else ""))
        if not args.yes and input("Merge this setup? Type \"yes\": ").strip().lower() != "yes":
            print("Cancelled. Nothing has been changed.")
            return 1
        safety = Backups(settings.data_dir, settings.db_path, settings.key_file, build_id()).create(
            ["settings", "history"], kind="preimport", live_db=db)
        setup_io.apply(db, box, data, passphrase=phrase, user="cli")
        print(f"Imported. Backup from before: {safety}. Restart the app.")
        return 0
    except setup_io.SetupError as exc:
        print(f"Error: {i18n.Translator().t(exc.key, 'en')}", file=sys.stderr)
        return 1


def scan_backups(folder: Path) -> list:
    """Backups (.zip) directly in the folder, newest first. Reads only the manifest. The full check with checksums
    and passphrase is done by ``restore``. Files that are not printfarm backups are skipped."""
    import zipfile
    from app.backup import FORMAT
    found = []
    for p in sorted(folder.glob("*.zip")) if folder.is_dir() else []:
        if p.name.startswith("._") or not p.is_file():
            continue
        try:
            with zipfile.ZipFile(p) as z:
                m = json.loads(z.read("manifest.json"))
        except (zipfile.BadZipFile, KeyError, ValueError, OSError):
            continue
        if not isinstance(m, dict) or m.get("format") != FORMAT:
            continue
        counts = m.get("counts") if isinstance(m.get("counts"), dict) else {}
        found.append({"path": p, "created_at": str(m.get("created_at") or ""), "printers": int(counts.get("printers", 0) or 0),
                      "jobs": int(counts.get("jobs", 0) or 0), "key": bool(m.get("key")),
                      "files": "files" in (m.get("sections") or [])})
    found.sort(key=lambda f: f["created_at"], reverse=True)
    return found


def backup_scan(folder: Path) -> int:
    """One line per backup, separated by tabs: file, created (local time, 24 h), printers, jobs, key, file archive (yes/no)."""
    for f in scan_backups(folder):
        when = f["created_at"]
        try:
            when = datetime.fromisoformat(when).astimezone().strftime("%Y-%m-%d %H:%M")
        except ValueError:
            pass
        name = str(f["path"]).replace("\t", " ").replace("\n", " ")
        print("\t".join([name, when, str(f["printers"]), str(f["jobs"]), "yes" if f["key"] else "no",
                         "yes" if f["files"] else "no"]))
    return 0


def _needs_key(path: Path) -> bool:
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            return bool(json.loads(z.read("manifest.json")).get("key"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        return False


def import_printers(path: Path, use_alt: bool = False) -> int:
    """Creates new printers or updates existing ones (same vendor and host).

    Never prints secrets. The app must be restarted to pick up the changes.
    """
    settings = load_settings()
    db = _open_db(settings)
    repo = PrinterRepo(db, SecretBox(load_or_create_key(settings.key_file)))
    auth = AuthService(db)
    data = json.loads(path.read_text(encoding="utf-8"))
    existing = {(r["vendor"], r["host"]): r["id"] for r in repo.list()}
    failed = 0
    for raw in data.get("printers", []):
        password = raw.get("_password_alt") if use_alt and raw.get("_password_alt") else raw.get("password")
        inp = PrinterInput(
            name=raw["name"], vendor=raw["vendor"], model=raw["model"], host=raw["host"],
            serial=raw.get("serial"), access_code=raw.get("access_code"),
            username=raw.get("username"), password=password,
            read_only=bool(raw["read_only"]) if "read_only" in raw else None,
        )
        key = (inp.vendor, inp.host.strip())
        try:
            if key in existing:
                repo.update(existing[key], inp)
                auth.audit("cli", "printer_updated", existing[key], "import-printers")
                print(f"Updated: {inp.name} ({inp.model})")
            else:
                pid = repo.create(inp)
                if raw.get("enabled") is False:
                    repo.set_enabled(pid, False)  # added, but the app does not connect until it is enabled
                auth.audit("cli", "printer_created", pid, "import-printers")
                print(f"Registered: {inp.name} ({inp.model})")
        except ValidationError as exc:
            failed += 1
            print(f"Error for {raw.get('name')}: {exc}", file=sys.stderr)
    print("Restart the app to connect with the new settings.")
    return 1 if failed else 0


def import_printer_template(path: Path, dry_run: bool = False) -> int:
    """The template from Settings › Printers › Import from file (app/printer_import.py): every row as New, Update,
    Unchanged or Error, then the rows without errors are saved. Never prints access codes or passwords.
    """
    from app import printer_import
    from app.i18n import Translator
    from app.racks import RackRepo

    settings = load_settings()
    db = _open_db(settings)
    repo = PrinterRepo(db, SecretBox(load_or_create_key(settings.key_file)))
    racks = RackRepo(db)
    tr = Translator()
    try:
        raw = path.read_bytes()
        table = printer_import.read_table(raw)
    except OSError as exc:
        print(f"Cannot read {path}: {exc.strerror}", file=sys.stderr)
        return 1
    except printer_import.FileError as exc:
        print(tr.text(exc.msg, "en"), file=sys.stderr)
        return 1
    rows = printer_import.plan(repo, racks, table)
    for r in rows:
        detail = "; ".join(tr.text(m, "en") for m in r.errors) or ", ".join(r.changes) or f"{r.vendor} {r.model}"
        if r.new_rack:
            detail += f"; new rack {r.new_rack}"
        print(f"Row {r.line}\t{tr.t('pimport.st.' + r.status, 'en')}\t{r.name}\t{detail}")
    n = printer_import.counts(rows)
    print(f"{n['new']} new, {n['update']} to update, {n['same']} unchanged, {n['error']} with errors.")
    if dry_run or not (n["new"] or n["update"]):
        print("Nothing saved.")
        return 1 if n["error"] else 0
    result = printer_import.apply(db, repo, racks, rows)
    auth = AuthService(db)
    for pid in result["created"]:
        auth.audit("cli", "printer_created", pid, "import-printers template")
    for pid in result["updated"]:
        auth.audit("cli", "printer_updated", pid, "import-printers template")
    print(f"Saved: {len(result['created'])} added, {len(result['updated'])} updated. "
          "Restart the app to connect with the new settings.")
    return 1 if n["error"] else 0


if __name__ == "__main__":
    sys.exit(main())
