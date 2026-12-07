from datetime import datetime, timezone

import pytest

from app.domain.status import Connection, Freshness, PrinterSnapshot, PrintState, StatusDelta

W = datetime(2026, 1, 1, tzinfo=timezone.utc)


def test_unreported_field_is_unknown_and_explicit_none_is_known():
    s = PrinterSnapshot("x")
    s.start_session(0, W)
    s.apply(StatusDelta(state="IDLE", job_name=None), 0, W)
    assert s.get("progress_pct").known is False
    assert s.get("job_name").known is True and s.get("job_name").value is None
    assert s.get("state").value is PrintState.IDLE


def test_partial_deltas_merge_without_erasing_other_fields():
    s = PrinterSnapshot("x")
    s.start_session(0, W)
    s.apply(StatusDelta(state="PRINTING", progress_pct=10.0, job_name="a"), 0, W)
    s.apply(StatusDelta(progress_pct=11.0), 1, W)
    assert s.get("job_name").value == "a"
    assert s.get("progress_pct").value == 11.0


def test_new_session_clears_fields():
    s = PrinterSnapshot("x")
    s.start_session(0, W)
    s.apply(StatusDelta(progress_pct=50.0), 0, W)
    s.set_connection(Connection.DISCONNECTED)
    s.start_session(5, W)
    assert s.get("progress_pct").known is False
    assert s.session == 2


def test_freshness():
    s = PrinterSnapshot("x")
    assert s.freshness(0, 10) is Freshness.NO_DATA
    s.start_session(0, W)
    # Connected is not status: until the first status message there is nothing to call fresh, and after half
    # a minute of silence a person is told (operator 2026-12-07).
    assert s.freshness(10, 10) is Freshness.NO_DATA
    assert not s.no_status(30) and s.no_status(30.1)
    s.touch(40, W)                                   # a keep-alive answer changes nothing
    assert s.freshness(41, 10) is Freshness.NO_DATA and s.no_status(41)
    s.apply(StatusDelta(state="IDLE"), 0, W)
    assert not s.no_status(100)
    assert s.freshness(10, 10) is Freshness.FRESH
    assert s.freshness(10.1, 10) is Freshness.STALE
    s.set_connection(Connection.DISCONNECTED)
    assert s.freshness(0, 10) is Freshness.STALE


def test_unknown_field_name_rejected():
    with pytest.raises(ValueError):
        StatusDelta(temperature=200)


def test_unknown_state_value_rejected_by_enum():
    # The adapter must translate unknown raw states into UNKNOWN + raw_state, not send them raw.
    with pytest.raises(ValueError):
        StatusDelta(state="SLICING")
