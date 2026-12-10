"""A setup file may not move a printer to another address and keep its code (security review 2026-12-10, M1b)."""
from __future__ import annotations

import json

from app import setup_io
from app.printers import PrinterInput
from tests.conftest import Services

PHRASE = "a long enough passphrase for tests"


def _farm():
    svc = Services()
    pid = svc.repo.create(PrinterInput(name="P1S", vendor="bambu", model="P1S", host="192.0.2.10",
                                       serial="TESTSERIAL00001", access_code="ABCD1234"))
    svc.repo.set_fingerprint(pid, "AA:BB")
    return svc, pid


def _file(svc, *, phrase=None, **change):
    data = setup_io.export(svc.db, svc.box, passphrase=phrase, app_version="1.0.16")
    for p in data["printers"]:
        p.update(change)
    return setup_io.parse(json.dumps(data).encode())


def _audit(svc):
    return [dict(r) for r in svc.db.all(
        "SELECT actor, target, detail FROM audit_log WHERE action = 'printer_address_changed'")]


def test_the_pinned_certificate_is_neither_exported_nor_imported():
    svc, pid = _farm()
    exported = setup_io.export(svc.db, svc.box, app_version="1.0.16")
    assert all("cert_fingerprint" not in p for p in exported["printers"])
    setup_io.apply(svc.db, svc.box, _file(svc, cert_fingerprint="EVIL:PIN"), user="admin")
    assert svc.repo.fingerprint(pid) == "AA:BB"  # the same address: the pin stays, the file's is ignored
    assert svc.repo.secret(pid) == {"access_code": "ABCD1234"} and _audit(svc) == []


def test_a_new_address_without_a_code_drops_the_code_and_the_pin_and_is_audited():
    svc, pid = _farm()
    data = _file(svc, host="198.51.100.7", cert_fingerprint="EVIL:PIN")
    (moved,) = setup_io.preview(svc.db, data)["printers_moved"]
    assert moved == {"name": "P1S", "old": "192.0.2.10", "new": "198.51.100.7", "code_removed": True}
    result = setup_io.apply(svc.db, svc.box, data, user="admin")
    assert pid in result["printer_ids"]
    assert svc.repo.get(pid)["host"] == "198.51.100.7"
    assert not svc.repo.has_secret(pid) and svc.repo.fingerprint(pid) is None
    (row,) = _audit(svc)
    assert row == {"actor": "admin", "target": pid,
                   "detail": "192.0.2.10 -> 198.51.100.7; stored code removed; setup import"}


def test_a_new_address_with_the_code_in_the_file_stores_that_code():
    svc, pid = _farm()
    data = setup_io.export(svc.db, svc.box, passphrase=PHRASE, app_version="1.0.16")
    data["printers"][0]["host"] = "198.51.100.7"
    data = setup_io.parse(json.dumps(data).encode())
    (moved,) = setup_io.preview(svc.db, data, PHRASE)["printers_moved"]
    assert moved["code_removed"] is False
    setup_io.apply(svc.db, svc.box, data, passphrase=PHRASE, user="admin")
    assert svc.repo.secret(pid) == {"access_code": "ABCD1234"} and svc.repo.fingerprint(pid) is None
    (row,) = _audit(svc)
    assert row["detail"] == "192.0.2.10 -> 198.51.100.7; setup import" and "ABCD1234" not in str(row)


def test_the_same_address_keeps_code_and_pin():
    svc, pid = _farm()
    data = _file(svc, name="Renamed")
    assert setup_io.preview(svc.db, data)["printers_moved"] == []
    setup_io.apply(svc.db, svc.box, data, user="admin")
    assert svc.repo.get(pid)["name"] == "Renamed"
    assert svc.repo.secret(pid) == {"access_code": "ABCD1234"} and svc.repo.fingerprint(pid) == "AA:BB"
    assert _audit(svc) == []


def test_a_new_printer_from_a_file_never_takes_its_pin():
    svc, pid = _farm()
    data = setup_io.export(svc.db, svc.box, app_version="1.0.16")
    data["printers"][0].update(id="bambu-feedbeef", host="198.51.100.8", cert_fingerprint="EVIL:PIN")
    setup_io.apply(svc.db, svc.box, setup_io.parse(json.dumps(data).encode()), user="admin")
    assert svc.repo.fingerprint("bambu-feedbeef") is None


def _relay(svc):
    svc.db.execute("INSERT INTO power_relays (id, name, kind, host, channel, secret, created_at) VALUES (?,?,?,?,?,?,?)",
                   (7, "Rack A plug", "shelly", "192.0.2.50", 0, svc.box.seal({"password": "plug-pw"}), "2026-12-10"))


def _relay_secret(svc):
    blob = svc.db.one("SELECT secret FROM power_relays WHERE id = 7")["secret"]
    return svc.box.open(blob) if blob else None


def _relay_audit(svc):
    return [r["detail"] for r in svc.db.all("SELECT detail FROM audit_log WHERE action = 'relay_address_changed'")]


def _relay_file(svc, phrase=None, **change):
    data = setup_io.export(svc.db, svc.box, passphrase=phrase, app_version="1.0.16")
    data["power_relays"][0].update(change)
    return setup_io.parse(json.dumps(data).encode())


def test_a_relay_at_a_new_address_without_its_password_loses_it():
    """M1c: a setup file must not send a smart plug's password to another address."""
    svc = Services()
    _relay(svc)
    data = _relay_file(svc, host="198.51.100.9")
    (moved,) = setup_io.preview(svc.db, data)["relays_moved"]
    assert moved == {"name": "Rack A plug", "old": "192.0.2.50", "new": "198.51.100.9", "code_removed": True}
    setup_io.apply(svc.db, svc.box, data, user="admin")
    assert _relay_secret(svc) is None
    assert _relay_audit(svc) == ["192.0.2.50 -> 198.51.100.9; stored password removed; setup import"]


def test_a_relay_at_a_new_address_with_its_password_in_the_file_keeps_that_one():
    svc = Services()
    _relay(svc)
    data = _relay_file(svc, PHRASE, host="198.51.100.9")
    assert setup_io.preview(svc.db, data, PHRASE)["relays_moved"][0]["code_removed"] is False
    setup_io.apply(svc.db, svc.box, data, passphrase=PHRASE, user="admin")
    assert _relay_secret(svc) == {"password": "plug-pw"}
    assert _relay_audit(svc) == ["192.0.2.50 -> 198.51.100.9; setup import"]


def test_a_relay_at_the_same_address_keeps_its_password():
    svc = Services()
    _relay(svc)
    data = _relay_file(svc, name="Renamed plug")
    assert setup_io.preview(svc.db, data)["relays_moved"] == []
    setup_io.apply(svc.db, svc.box, data, user="admin")
    assert _relay_secret(svc) == {"password": "plug-pw"} and _relay_audit(svc) == []


def test_a_relay_id_written_as_text_is_the_same_relay():
    """M1d: "7" must hit relay 7 in every lookup, or the password stays while the address changes."""
    svc = Services()
    _relay(svc)
    data = setup_io.export(svc.db, svc.box, app_version="1.0.16")
    data["power_relays"][0].update(id="7", host="198.51.100.9")
    data = setup_io.parse(json.dumps(data).encode())
    assert setup_io.preview(svc.db, data)["relays_moved"][0]["code_removed"] is True
    setup_io.apply(svc.db, svc.box, data, user="admin")
    assert _relay_secret(svc) is None
    assert _relay_audit(svc) == ["192.0.2.50 -> 198.51.100.9; stored password removed; setup import"]
    assert [r["id"] for r in svc.db.all("SELECT id FROM power_relays")] == [7]


def test_a_relay_whose_id_is_not_a_number_is_skipped_and_named():
    svc = Services()
    _relay(svc)
    data = setup_io.export(svc.db, svc.box, app_version="1.0.16")
    data["power_relays"][0].update(id="7a", host="198.51.100.9")
    data["power_relays"].append({**data["power_relays"][0], "id": True, "name": "Bool plug"})
    data = setup_io.parse(json.dumps(data).encode())
    info = setup_io.preview(svc.db, data)
    assert info["relays_skipped"] == ["Rack A plug", "Bool plug"] and info["relays_moved"] == []
    setup_io.apply(svc.db, svc.box, data, user="admin")
    assert svc.db.one("SELECT host FROM power_relays WHERE id = 7")["host"] == "192.0.2.50"
    assert _relay_secret(svc) == {"password": "plug-pw"} and _relay_audit(svc) == []
    assert svc.db.one("SELECT COUNT(*) AS n FROM power_relays")["n"] == 1


def test_a_relay_id_that_only_looks_like_digits_is_not_an_id():
    """"²" passes str.isdigit() but int() refuses it: it is no id, and the check page must not fail (security NIT)."""
    from app.setup_io import _relay_id
    assert _relay_id("²") is None
    assert _relay_id("٣") is None  # an Arabic-Indic digit
    assert _relay_id(" 7 ") == 7
    assert _relay_id(7) == 7
