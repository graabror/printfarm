"""Recording of real status messages from one Bambu printer (read only), anonymised.

Usage:  .venv/bin/python scripts/capture_bambu.py "<name or id>" [--seconds 60]

Fetches the printer and the access code from the app's database (registered with import-printers), connects to
MQTT over TLS, asks for the full status (pushall) and firmware (get_version) and records all messages for the
given time. No other commands are sent. No files are transferred.

- The certificate is checked against the fingerprint the app has stored. If it is missing, the fingerprint is
  shown
  without being stored.
- If the printer rejects the connection (for example because too many clients are connected), the script exits
  without new attempts.
- The result is stored anonymised in data/captures/<model>_<time>.json (outside Git). The operator looks
  over the file before it is copied to tests/fixtures/bambu/.
- Never writes the access code, serial number or IP to the terminal.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import secrets
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.bambu import mqtt  # noqa: E402
from app.adapters.bambu.adapter import DEFAULT_PORT, USERNAME, fingerprint, split_host, tls_context  # noqa: E402
from app.adapters.bambu.anonymize import Anonymizer  # noqa: E402
from app.adapters.bambu.codec import get_version, pushall  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.printers import PrinterRepo  # noqa: E402
from app.secretbox import SecretBox, load_or_create_key  # noqa: E402

INTERESTING = ("nozzle_diameter", "nozzle_type", "chamber_temper", "device", "ams", "vt_tray", "hms",
               "print_error", "sdcard", "storage", "upgrade_state", "ipcam", "xcam", "lights_report", "net")


def summarize(messages):
    """A short overview of which fields the printer sends (to the terminal, without identifying values)."""
    keys = set()
    for m in messages:
        p = m["msg"].get("print") or {}
        keys |= set(p.keys())
    out = {"messages": len(messages), "print_keys": len(keys),
           "has": {k: (k in keys) for k in INTERESTING}}
    for m in messages:
        dev = (m["msg"].get("print") or {}).get("device")
        if isinstance(dev, dict):
            out["device_keys"] = sorted(dev.keys())
            ext = dev.get("extruder")
            if isinstance(ext, dict):
                out["extruder_keys"] = sorted(ext.keys())
                info = ext.get("info")
                if isinstance(info, list):
                    out["extruders"] = len(info)
            break
    for m in messages:
        ams = (m["msg"].get("print") or {}).get("ams")
        if isinstance(ams, dict) and isinstance(ams.get("ams"), list):
            out["ams_units"] = [{k: a.get(k) for k in ("id", "info", "humidity", "humidity_raw", "temp")
                                 if k in a} | {"trays": len(a.get("tray") or [])} for a in ams["ams"]]
            break
    mods = []
    for m in messages:
        info = m["msg"].get("info") or {}
        if info.get("command") == "get_version":
            mods = [{"name": x.get("name"), "sw_ver": x.get("sw_ver"), "hw_ver": x.get("hw_ver"),
                     "product_name": x.get("product_name")} for x in info.get("module") or []]
    out["modules"] = mods
    return out


async def capture(repo: PrinterRepo, row, seconds: float):
    secret = repo.secret(row["id"])
    code = secret.get("access_code")
    if not code:
        raise SystemExit("No access code in the database. Run import-printers first.")
    host, port = split_host(row["host"], DEFAULT_PORT)
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, ssl=tls_context(), server_hostname=host), 10)
    messages = []
    try:
        der = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        fp, known = fingerprint(der), repo.fingerprint(row["id"])
        if known and known != fp:
            raise SystemExit("The certificate differs from the one the app has stored. Aborting.")
        if not known:
            print("No stored certificate for the printer. Fingerprint (not stored):", fp[:23] + "…")
        writer.write(mqtt.connect("printfarm-capture-" + secrets.token_hex(3), USERNAME, code, 30))
        await writer.drain()
        pkt = await asyncio.wait_for(mqtt.read_packet(reader), 10)
        if pkt.type != mqtt.CONNACK or len(pkt.body) < 2 or pkt.body[1] != 0:
            raise SystemExit("The printer rejected the connection (login, or too many clients). No new attempts.")
        writer.write(mqtt.subscribe(1, f"device/{row['serial']}/report", 0))
        await writer.drain()
        pkt = await asyncio.wait_for(mqtt.read_packet(reader), 10)
        if pkt.type != mqtt.SUBACK or len(pkt.body) < 3 or pkt.body[2] == 0x80:
            raise SystemExit("Abonnement avvist.")
        req = f"device/{row['serial']}/request"
        for i, make in enumerate((get_version, pushall), start=1):
            writer.write(mqtt.publish(req, json.dumps(make(i)).encode(), 1, i + 1))
        await writer.drain()
        t0 = time.monotonic()
        end = t0 + seconds
        last_ping = t0
        while time.monotonic() < end:
            if time.monotonic() - last_ping > 20:
                writer.write(mqtt.pingreq())
                last_ping = time.monotonic()
            try:
                pkt = await asyncio.wait_for(mqtt.read_packet(reader), max(0.1, min(5, end - time.monotonic())))
            except asyncio.TimeoutError:
                continue
            if pkt.type != mqtt.PUBLISH:
                continue
            _topic, qos, pid, payload = mqtt.parse_publish(pkt)
            if qos == 1 and pid is not None:
                writer.write(mqtt.puback(pid))
            try:
                msg = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                continue
            messages.append({"t": round(time.monotonic() - t0, 2), "msg": msg})
    finally:
        try:
            writer.write(mqtt.disconnect())
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), 2)
        except Exception:
            pass
    return messages


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("printer", help="name or id in the app's database")
    ap.add_argument("--seconds", type=float, default=60)
    a = ap.parse_args()
    settings = load_settings()
    repo = PrinterRepo(Database(settings.db_path), SecretBox(load_or_create_key(settings.key_file)))
    rows = [r for r in repo.list() if r["vendor"] == "bambu" and a.printer in (r["id"], r["name"])]
    if len(rows) != 1:
        print("Did not find exactly one Bambu printer with that name or id.", file=sys.stderr)
        return 2
    row = rows[0]
    print(f"Tar opp {row['name']} ({row['model']}) i {a.seconds:.0f} s. Bare lesing.")
    messages = asyncio.run(capture(repo, row, a.seconds))
    anon = Anonymizer(row["serial"] or "")
    clean = [{"t": m["t"], "msg": anon.value(m["msg"])} for m in messages]
    out_dir = settings.data_dir / "captures"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"{row['model'].replace(' ', '')}_{stamp}.json"
    path.write_text(json.dumps({"model": row["model"], "captured": stamp, "messages": clean},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summarize(clean), ensure_ascii=False, indent=1))
    print(f"Lagret anonymisert: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
