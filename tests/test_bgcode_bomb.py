"""A .bgcode block that inflates past the limit (a zlib bomb) is not unpacked in full."""
from __future__ import annotations

import time
import tracemalloc

from app.files.profile import MAX_METADATA, FileFormatError, read_profile
from app.files.settings import MAX_TEXT, inflate, read_settings
from tests.conftest import raises_key
from tests.fakes import files


def _bounded(fn):
    """Run fn and check it was quick and did not hold anything near the bomb's size in memory."""
    tracemalloc.start()
    t0 = time.monotonic()
    try:
        out = fn()
    finally:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    assert time.monotonic() - t0 < 5
    assert peak < 3 * MAX_TEXT
    return out


def test_inflate_stops_at_the_limit():
    import zlib
    assert inflate(zlib.compress(b"a=1\n"), 1) == b"a=1\n"
    assert inflate(zlib.compress(b"x" * 100), 1, limit=100) == b"x" * 100
    assert inflate(zlib.compress(b"x" * 101), 1, limit=100) is None
    assert inflate(zlib.compress(b"x" * 100)[:-3], 1) is None  # cut short
    assert inflate(b"not zlib", 1) is None
    assert inflate(b"plain", 0) == b"plain"
    assert inflate(b"plain", 2) is None


def test_slicer_block_bomb_gives_empty_settings(tmp_path):
    p = files.bgcode(tmp_path / "bomb.bgcode", bomb=(2, 64 * MAX_TEXT))
    st = _bounded(lambda: read_settings(p, "bgcode"))
    assert st["layer_height"] is None and st["infill"] is None
    # the printer metadata is normal, so the file passes upload
    assert read_profile(p, p.name).printer_key == "COREONE"


def test_bomb_does_not_hide_the_other_blocks(tmp_path):
    p = files.bgcode(tmp_path / "bomb.bgcode", bomb=(2, MAX_TEXT + 1), settings={"layer_height": "0.2"})
    assert read_settings(p, "bgcode")["layer_height"] == 0.2


def test_printer_metadata_bomb_is_refused(tmp_path):
    p = files.bgcode(tmp_path / "bomb.bgcode", bomb=(3, 64 * MAX_METADATA))
    with raises_key(FileFormatError, "file.err.bgcode_meta_too_big"):
        _bounded(lambda: read_profile(p, p.name))


def test_a_file_that_fails_is_read_once(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import app.files.settings as settings_mod
    from app.domain.projects import ProjectService
    calls = []

    def boom(path, fmt):
        calls.append(path)
        raise MemoryError

    monkeypatch.setattr(settings_mod, "read_settings", boom)
    svc = ProjectService.__new__(ProjectService)
    svc._settings_cache = {}
    svc.jobs = SimpleNamespace(archive=SimpleNamespace(
        get=lambda fid: {"stored_path": str(tmp_path / "x.bgcode"), "profile": {"format": "bgcode"}}))
    assert svc.file_settings(7)["layer_height"] is None
    assert svc.file_settings(7)["layer_height"] is None
    assert len(calls) == 1
