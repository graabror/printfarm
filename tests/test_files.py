"""File validation: model, nozzle and material are read from the file, not from the file extension."""
from __future__ import annotations

import pytest

from app.files.profile import MISMATCH, OK, UNKNOWN, FileFormatError, check, read_profile
from tests.conftest import keys_of, raises_key
from tests.fakes import files


def test_bambu_3mf_ok_and_md5(tmp_path):
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf")
    prof = read_profile(p, p.name)
    assert (prof.printer_key, prof.nozzle, prof.materials) == ("C12", 0.6, ("PETG",))
    assert prof.plate_param == "Metadata/plate_1.gcode" and len(prof.gcode_md5) == 32
    assert check(prof, vendor="bambu", model="P1S", printer_nozzle=0.6).status == OK


@pytest.mark.parametrize("kwargs,printer_nozzle,expect,text", [
    ({"nozzle": "0.4"}, 0.6, MISMATCH, "file.chk.nozzle"),
    ({"model_id": "N2S"}, 0.6, MISMATCH, "file.chk.model"),
    ({}, None, UNKNOWN, "file.chk.printer_nozzle_unknown"),
])
def test_bambu_3mf_wrong_profile(tmp_path, kwargs, printer_nozzle, expect, text):
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf", **kwargs)
    v = check(read_profile(p, p.name), vendor="bambu", model="P1S", printer_nozzle=printer_nozzle)
    assert v.status == expect and text in keys_of(v.reasons), v


def test_any_material_is_accepted_by_the_file_check(tmp_path):
    """All materials are approved (2026-11-23). The material is checked against what the printer has loaded at
    the start.
    """
    for mat in ("PLA", "ASA", "TPU", "PA-CF"):
        p = files.bambu_3mf(tmp_path / f"{mat}.gcode.3mf", filaments=[mat])
        assert check(read_profile(p, p.name), vendor="bambu", model="P1S", printer_nozzle=0.6).status == OK


def test_multi_filament_fits_only_where_it_is_turned_on(tmp_path):
    """Multi-filament F2/F4: P1S, P2S and H2S take files with several filaments (the AMS is checked per printer).
    Others do not.
    """
    p = files.bambu_3mf(tmp_path / "to.gcode.3mf", filaments=["PETG", "ASA"])
    prof = read_profile(p, p.name)
    assert check(prof, vendor="bambu", model="P1S", printer_nozzle=0.6).status == OK
    # The file is sliced for P1S, so H2S gets a model mismatch, but not the multi-filament block
    assert "file.chk.multi_material" not in keys_of(check(prof, vendor="bambu", model="H2S", printer_nozzle=0.6).reasons)
    v = check(prof, vendor="bambu", model="H2D", printer_nozzle=0.6)
    assert v.status == MISMATCH and "file.chk.multi_material" in keys_of(v.reasons)
    old = type(prof).from_dict({**prof.to_dict(), "filaments": []})  # read before F1: does not know which filaments
    assert "file.chk.multi_material" in keys_of(check(old, vendor="bambu", model="P1S", printer_nozzle=0.6).reasons)


def test_bambu_3mf_reads_each_filament(tmp_path):
    """Multi-filament F1: id, material, colour and consumption per filament. Unused filaments (0 g) are not
    included.
    """
    p = files.bambu_3mf(tmp_path / "to.gcode.3mf", filament_tags=[
        '<filament id="1" tray_info_idx="GFG99" type="PETG" color="#161616" used_m="13.9" used_g="42.07" />',
        '<filament id="2" type="PLA" color="#FFFFFF" used_g="0.00"/>',  # exists in the project, not on the plate
        '<filament used_g="18.5" color="#F72323FF" type="asa" id="3"/>',  # another order, colour with alpha
        '<filament id="4" type="TPU" color="rød"/>',  # unknown colour and consumption
    ])
    prof = read_profile(p, p.name)
    assert prof.filaments == (
        {"id": 1, "type": "PETG", "color": "#161616", "used_g": 42.07},
        {"id": 3, "type": "ASA", "color": "#f72323", "used_g": 18.5},
        {"id": 4, "type": "TPU", "color": None, "used_g": None},
    )
    assert prof.materials == ("PETG", "ASA", "TPU")
    assert type(prof).from_dict(prof.to_dict()) == prof


def test_unused_filament_does_not_count_as_multi_material(tmp_path):
    p = files.bambu_3mf(tmp_path / "en.gcode.3mf", filament_tags=[
        '<filament id="1" type="PETG" color="#000000" used_g="5"/>',
        '<filament id="2" type="ASA" color="#ffffff" used_g="0"/>'])
    assert check(read_profile(p, p.name), vendor="bambu", model="P1S", printer_nozzle=0.6).status == OK


def test_old_profile_without_filaments_still_loads():
    from app.files.profile import FileProfile
    prof = FileProfile.from_dict({"format": "bambu_3mf", "materials": ["PETG"]})
    assert prof.filaments == () and prof.materials == ("PETG",)


def test_unsliced_or_multi_plate_3mf_is_refused(tmp_path):
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf", plates=0)
    with raises_key(FileFormatError, "file.err.no_gcode"):
        read_profile(p, p.name)
    p = files.bambu_3mf(tmp_path / "b.gcode.3mf", plates=2)
    with raises_key(FileFormatError, "file.err.multi_plate"):
        read_profile(p, p.name)


def test_renamed_file_is_not_trusted(tmp_path):
    p = tmp_path / "x.gcode.3mf"
    p.write_bytes(b"ikke en zip")
    with pytest.raises(FileFormatError):
        read_profile(p, p.name)


def test_bgcode_core_one_vs_core_one_l(tmp_path):
    p = files.bgcode(tmp_path / "a.bgcode")
    prof = read_profile(p, p.name)
    assert (prof.printer_key, prof.nozzle, prof.materials, prof.estimated_s) == ("COREONE", 0.4, ("PETG",), 605)
    assert check(prof, vendor="prusa", model="CORE One", printer_nozzle=0.4).status == OK
    assert check(prof, vendor="prusa", model="CORE One L", printer_nozzle=0.4).status == MISMATCH
    assert check(prof, vendor="bambu", model="P1S", printer_nozzle=0.4).status == MISMATCH


def test_truncated_or_corrupt_bgcode_is_refused(tmp_path):
    p = files.bgcode(tmp_path / "a.bgcode", truncate=7)
    with raises_key(FileFormatError, "file.err.bgcode_truncated"):
        read_profile(p, p.name)
    p = files.bgcode(tmp_path / "b.bgcode", bad_crc=True)
    with raises_key(FileFormatError, "file.err.bgcode_checksum"):
        read_profile(p, p.name)


def test_plain_gcode_metadata(tmp_path):
    p = files.prusa_gcode(tmp_path / "a.gcode", model="COREONEL")
    prof = read_profile(p, p.name)
    assert (prof.printer_key, prof.nozzle, prof.materials) == ("COREONEL", 0.4, ("PETG",))
    assert check(prof, vendor="prusa", model="CORE One L", printer_nozzle=0.4).status == OK


def test_unconfirmed_model_is_unknown_not_ok(tmp_path):
    p = files.bambu_3mf(tmp_path / "a.gcode.3mf")
    v = check(read_profile(p, p.name), vendor="bambu", model="Ukjent modell", printer_nozzle=0.6)
    assert v.status == MISMATCH or v.status == UNKNOWN
    assert "file.chk.model_unconfirmed" in keys_of(v.reasons)
