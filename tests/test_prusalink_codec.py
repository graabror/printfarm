"""PrusaLink answers: states, time units (seconds), partial job data and errors."""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.adapters.prusalink.codec import job_display_name, job_id, parse_status
from app.domain.status import PrinterSnapshot, PrintState
from tests.fakes.prusalink import fixture

W = datetime(2026, 1, 1, tzinfo=timezone.utc)


def snap(*deltas):
    s = PrinterSnapshot("c")
    s.start_session(0, W)
    for i, d in enumerate(deltas):
        s.apply(d, i, W)
    return s


def test_idle_has_explicit_no_job():
    s = snap(parse_status(fixture("status_idle.json")))
    assert s.get("state").value is PrintState.IDLE
    assert s.get("job_name").known and s.get("job_name").value is None
    assert s.get("progress_pct").known and s.get("progress_pct").value is None


def test_printing_seconds_are_seconds():
    s = snap(parse_status(fixture("status_printing.json"), "petg.bgcode"))
    assert s.get("state").value is PrintState.PRINTING
    assert s.get("progress_pct").value == 12.0
    assert s.get("remaining_s").value == 3720
    assert s.get("job_name").value == "petg.bgcode"


def test_snapshot_semantics_missing_job_fields_become_unknown():
    s = snap(parse_status(fixture("status_printing.json"), "petg.bgcode"),
             parse_status(fixture("status_printing_partial_job.json")))
    assert s.get("progress_pct").known is False
    assert s.get("remaining_s").known is False
    assert s.get("job_name").known is False  # name not fetched yet for this reading


def test_ready_maps_to_idle_with_raw_state():
    s = snap(parse_status(fixture("status_ready.json")))
    assert s.get("state").value is PrintState.IDLE
    assert s.get("raw_state").value == "READY"


def test_attention_and_printer_error():
    s = snap(parse_status(fixture("status_attention.json")))
    assert s.get("state").value is PrintState.ATTENTION
    (err,) = s.get("errors").value
    assert err.code == "PRUSALINK" and err.message == "Filament runout"


def test_unknown_state():
    s = snap(parse_status(fixture("status_unknown_state.json")))
    assert s.get("state").value is PrintState.UNKNOWN
    assert s.get("raw_state").value == "SELF_TEST"


def test_out_of_range_progress_is_unknown():
    s = snap(parse_status({"job": {"id": 1, "progress": 140, "time_remaining": -1}, "printer": {"state": "PRINTING"}}))
    assert s.get("progress_pct").known is False and s.get("remaining_s").known is False


def test_missing_printer_object_is_protocol_error():
    with pytest.raises(ValueError):
        parse_status({"job": {}})


def test_job_helpers():
    assert job_id(fixture("status_printing.json")) == 421
    assert job_id(fixture("status_idle.json")) is None
    assert job_display_name(fixture("job_printing.json")) == "petg_testbrikke_0.4n_COREONE.bgcode"


def test_temperatures_from_printer_object_and_no_filament_or_chamber():
    from app.adapters.prusalink.codec import parse_status
    d = parse_status({"printer": {"state": "PRINTING", "temp_nozzle": 250.2, "target_nozzle": 250.0,
                                  "temp_bed": 85.0, "target_bed": 85.0}}).values
    assert (d["nozzle_temp"], d["nozzle_target"], d["bed_temp"], d["bed_target"]) == (250.2, 250.0, 85.0, 85.0)
    assert "filament" not in d and "chamber_temp" not in d  # not reported: stays unknown
