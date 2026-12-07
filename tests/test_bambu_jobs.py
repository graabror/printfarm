"""Bambu LAN adapter: FTPS transfer and project_file over MQTT against a fake printer."""
from __future__ import annotations

import pytest

from app.adapters.base import (
    CertificateMismatch,
    RemoteFile,
    StartRejected,
    StartSpec,
    StartUncertain,
    UploadFailed,
)
from tests.conftest import raises_key, wait_until
from tests.fakes.bambu import FakeBambuFtps, FakeBambuPrinter
from tests.test_bambu_adapter import MemFP, manager_for

pytestmark = pytest.mark.anyio


@pytest.fixture
async def rig(tmp_path, clock):
    printer = FakeBambuPrinter(tmp_path)
    await printer.start()
    ftps = FakeBambuFtps(printer._ctx, printer.access_code)
    await ftps.start()
    fp = MemFP()
    m = manager_for(printer, clock, fp, keepalive=5)
    m.adapters["p1s"].ftps_port = ftps.port
    m.adapters["p1s"].upload_retry_delay_s = 0  # the retry is still made; the test does not wait for it
    await m.start()
    await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED" and fp.value is not None)
    yield printer, ftps, m, fp
    await m.stop()
    await ftps.stop()
    await printer.stop()


def spec(name="Lokk_pf1234abcd.gcode.3mf", feeder="ams:0"):
    return StartSpec(remote=RemoteFile("sdcard", name, name, 10), marker="pf1234abcd",
                     plate_param="Metadata/plate_1.gcode", gcode_md5="d" * 32, feeder=feeder)


async def test_upload_verifies_size_and_never_overwrites(rig, tmp_path):
    printer, ftps, m, _ = rig
    src = tmp_path / "a.gcode.3mf"
    src.write_bytes(b"x" * 200_000)
    remote = await m.adapters["p1s"].upload(str(src), "a_pf1.gcode.3mf")
    assert remote == RemoteFile("sdcard", "a_pf1.gcode.3mf", "a_pf1.gcode.3mf", 200_000)
    assert ftps.files["a_pf1.gcode.3mf"] == src.read_bytes()
    # The same file again (for example a new transfer after a rejected start): accepted without a new send
    assert (await m.adapters["p1s"].upload(str(src), "a_pf1.gcode.3mf")).size == 200_000
    # Another file with the same name: never overwrite
    other = tmp_path / "b.gcode.3mf"
    other.write_bytes(b"y" * 10)
    with raises_key(UploadFailed, "upload.err.exists"):
        await m.adapters["p1s"].upload(str(other), "a_pf1.gcode.3mf")
    assert ftps.files["a_pf1.gcode.3mf"] == src.read_bytes()  # uendret


async def test_partial_upload_is_detected_and_deleted(rig, tmp_path):
    printer, ftps, m, _ = rig
    ftps.truncate = 1000
    src = tmp_path / "a.gcode.3mf"
    src.write_bytes(b"x" * 50_000)
    with raises_key(UploadFailed, "upload.err.size_deleted"):
        await m.adapters["p1s"].upload(str(src), "b_pf2.gcode.3mf")
    assert "b_pf2.gcode.3mf" not in ftps.files


async def test_h2s_426_after_complete_stor_is_accepted_only_with_full_size(rig, tmp_path):
    """H2S answers 426 after STOR even though the whole file has been received (physically observed 2026-11-23).
    """
    printer, ftps, m, _ = rig
    ftps.stor_reply = "426 Failure reading network stream."
    src = tmp_path / "a.gcode.3mf"
    src.write_bytes(b"x" * 60_000)
    assert (await m.adapters["p1s"].upload(str(src), "h_pf4.gcode.3mf")).size == 60_000
    # 426 and an incomplete file: deleted and fails as before
    ftps.truncate = 100
    with raises_key(UploadFailed, "upload.err.size_deleted"):
        await m.adapters["p1s"].upload(str(src), "h_pf5.gcode.3mf")
    assert "h_pf5.gcode.3mf" not in ftps.files
    # Other temporary errors (for example 452 storage full): deleted and fails
    ftps.truncate, ftps.stor_reply = None, "452 Insufficient storage."
    with raises_key(UploadFailed, "upload.err.broken"):
        await m.adapters["p1s"].upload(str(src), "h_pf6.gcode.3mf")
    assert "h_pf6.gcode.3mf" not in ftps.files


async def test_ftps_with_other_certificate_is_refused(rig, tmp_path):
    printer, ftps, m, fp = rig
    fp.value = "00:" * 31 + "00"
    src = tmp_path / "a.gcode.3mf"
    src.write_bytes(b"x")
    with pytest.raises(CertificateMismatch):
        await m.adapters["p1s"].upload(str(src), "c_pf3.gcode.3mf")
    assert ftps.files == {}


async def test_project_file_payload_and_ack(rig):
    printer, _, m, _ = rig
    await m.adapters["p1s"].start(spec())
    req = [r["payload"]["print"] for r in printer.requests if r["payload"].get("print", {}).get("command") == "project_file"]
    assert len(req) == 1
    p = req[0]
    assert p["url"] == "file:///sdcard/Lokk_pf1234abcd.gcode.3mf"
    assert p["param"] == "Metadata/plate_1.gcode" and p["md5"] == "d" * 32
    assert p["subtask_name"] == "Lokk_pf1234abcd"  # readable name that contains the marker
    assert p["use_ams"] is True and p["ams_mapping"] == [0]
    assert [r["qos"] for r in printer.requests if "print" in r["payload"]] == [1]
    await wait_until(lambda: m.view("p1s")["fields"]["job_name"]["value"] == "Lokk_pf1234abcd")


async def test_external_spool_mapping(rig):
    printer, _, m, _ = rig
    await m.adapters["p1s"].start(spec(feeder="external"))
    p = [r["payload"]["print"] for r in printer.requests if "print" in r["payload"]][-1]
    assert p["use_ams"] is False and p["ams_mapping"] == []


async def test_explicit_fail_is_rejected(rig):
    printer, _, m, _ = rig
    printer.project_file_mode = "fail"
    with pytest.raises(StartRejected):
        await m.adapters["p1s"].start(spec())


async def test_no_echo_is_uncertain(rig):
    printer, _, m, _ = rig
    printer.project_file_mode = "silent"
    m.adapters["p1s"].start_ack_timeout_s = 0.2
    with pytest.raises(StartUncertain):
        await m.adapters["p1s"].start(spec())


async def test_connection_lost_after_send_is_uncertain(rig):
    printer, _, m, _ = rig
    printer.project_file_mode = "drop"
    with pytest.raises(StartUncertain):
        await m.adapters["p1s"].start(spec())


async def test_no_session_means_not_sent(rig):
    printer, _, m, _ = rig
    await printer.stop()
    await wait_until(lambda: m.view("p1s")["connection"] != "CONNECTED")
    with raises_key(StartRejected, "start.err.not_sent"):
        await m.adapters["p1s"].start(spec())
    assert not any(r["payload"].get("print", {}).get("command") == "project_file" for r in printer.requests)
