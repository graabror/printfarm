"""Prusa MK4S, XL, XL 2T, XL 5T and HT90 (operator 2026-12-06): assumed support with full control on test
printers.

The keys and the metadata imitate files the operator sliced in PrusaSlicer 2.9.7 (2026-12-06). The files
themselves are not in Git: the tests build synthetic files with the same fields.
"""
from __future__ import annotations

from app import models
from app.files.profile import MISMATCH, OK, FileProfile, check, read_profile
from app.printers import MODELS
from tests.fakes.files import bgcode, prusa_gcode

NEW = ("MINI", "MK3.5", "MK3.9", "MK3.9S", "MK4", "MK4S", "XL", "XL 2T", "XL 5T", "HT90", "HT90 HT")


def _bgcode(key, mats=("PLA",)):
    return FileProfile(format="bgcode", printer_key=key, nozzle=0.4, materials=tuple(mats))


def test_new_prusa_models_can_be_chosen_and_are_not_read_only():
    for m in NEW:
        assert m in MODELS["prusa"]
        assert not models.read_only_model(m) and models.assumed_model(m)
        assert models.profile(m).storage == ("usb",)
    assert models.form_family("prusa", "MK4S") == models.form_family("prusa", "MK4") == "bedslinger"
    assert {models.form_family("prusa", m) for m in ("XL", "XL 2T", "XL 5T")} == {"open"}
    assert models.profile("XL 2T").nozzles == 2 and models.profile("XL 5T").nozzles == 5
    assert models.display_model("XLP5T") == "Prusa XL 5T"
    assert models.display_model("XL") == "Prusa XL" and models.display_model("XLIS") == "Prusa XL"
    assert models.display_model("HT90") == "Prusa HT90"


def test_file_check_keeps_models_apart():
    ok = lambda key, m: check(_bgcode(key), vendor="prusa", model=m, printer_nozzle=0.4).status
    assert ok("MK4S", "MK4S") == OK
    assert ok("MK4S", "CORE One") == MISMATCH and ok("COREONE", "MK4S") == MISMATCH
    # MK4 and MK4S are kept apart: the printer rejects files for the other model.
    assert ok("MK4IS", "MK4") == OK and ok("MK4", "MK4") == OK
    assert ok("MK4S", "MK4") == MISMATCH and ok("MK4IS", "MK4S") == MISMATCH and ok("MK4", "MK4S") == MISMATCH
    assert ok("XLP2T", "XL 2T") == OK and ok("XLP5T", "XL 5T") == OK
    assert ok("XLP2T", "XL 5T") == MISMATCH and ok("XLP5T", "XL 2T") == MISMATCH
    assert ok("XLIS", "XL") == OK and ok("XLIS", "XL 2T") == MISMATCH
    assert ok("XLP2T", "XL") == MISMATCH
    # Original XL, XL+ and older profiles (PrusaResearch 2.5.18) are accepted by the number of heads.
    for keys, model in ((("XLIS", "XLP1T"), "XL"), (("XLP2T", "XL2IS", "XL2"), "XL 2T"), (("XLP5T", "XL5IS", "XL5"), "XL 5T")):
        for key in keys:
            assert ok(key, model) == OK, (key, model)
            for other in {"XL", "XL 2T", "XL 5T"} - {model}:
                assert ok(key, other) == MISMATCH, (key, other)
    # OrcaSlicer writes M862.3 P "XL" for all XLs, and the firmware accepts it.
    for m in ("XL", "XL 2T", "XL 5T"):
        assert ok("XL", m) == OK
    assert ok("HT90", "HT90") == OK and ok("HT90", "CORE One") == MISMATCH


def test_xl_files_list_every_head_but_only_used_heads_count(tmp_path):
    # Like 5t.bgcode: five heads in the setup, only head 1 (PETG) and 2 (PLA) have filament.
    two = read_profile(bgcode(tmp_path / "a.bgcode", model="XLP5T", filament="PETG;PLA;PETG;PETG;ABS",
                              nozzle="0.4,0.4,0.4,0.4,0.4", used_g="16.48, 327.68, 0.00, 0.00, 0.00"), "a.bgcode")
    assert two.printer_key == "XLP5T" and two.materials == ("PETG", "PLA") and two.nozzle == 0.4
    assert check(two, vendor="prusa", model="XL 5T", printer_nozzle=0.4).status == MISMATCH  # flerfilament
    one = read_profile(bgcode(tmp_path / "b.bgcode", model="XLP5T", filament="PETG;PLA;PETG;PETG;ABS",
                              nozzle="0.4,0.6,0.4,0.4,0.4", used_g="0.00, 327.68, 0.00, 0.00, 0.00"), "b.bgcode")
    assert one.materials == ("PLA",) and one.nozzle == 0.6
    assert check(one, vendor="prusa", model="XL 5T", printer_nozzle=0.6, material="PLA").status == OK


def test_tools_without_usage_or_with_mixed_nozzles_count_as_all_used(tmp_path):
    p = read_profile(bgcode(tmp_path / "c.bgcode", model="XLP2T", filament="PETG;PLA", nozzle="0.4,0.6"), "c.bgcode")
    assert p.materials == ("PETG", "PLA") and p.nozzle is None  # different nozzles: unknown, not guessed


def test_ht90_gcode_without_m862_is_read_from_the_comments(tmp_path):
    p = read_profile(prusa_gcode(tmp_path / "h.gcode", model="HT90", nozzle="0.25", m862=False), "h.gcode")
    assert (p.format, p.printer_key, p.nozzle, p.materials) == ("gcode", "HT90", 0.25, ("PETG",))
    assert check(p, vendor="prusa", model="HT90", printer_nozzle=0.25, material="PETG").status == OK


def test_orcaslicer_gcode_uses_the_printers_own_model_check(tmp_path):
    # Like the Orca 2.5.3 files 2026-12-06: M862.3 P "MK4" and "; printer_model = Prusa MK4".
    path = tmp_path / "o.gcode"
    path.write_text('M862.3 P "MK4" ; printer model check\nG28\n; filament_type = PLA\n; nozzle_diameter = 0.4\n'
                    "; printer_model = Prusa MK4\n; filament used [g] = 4.06\n", encoding="utf-8")
    p = read_profile(path, "o.gcode")
    assert (p.printer_key, p.nozzle, p.materials) == ("MK4", 0.4, ("PLA",))
    assert check(p, vendor="prusa", model="MK4", printer_nozzle=0.4).status == OK
    assert check(p, vendor="prusa", model="MK4S", printer_nozzle=0.4).status == MISMATCH


def test_single_tool_buddy_models_and_ht90_high_temp_keep_their_files_apart():
    """The keys from PrusaResearch 2.5.18 and PrusaProHT 1.1.1, and M862.3 from OrcaSlicer 2.5.3 (2026-12-06).
    """
    ok = lambda key, m: check(_bgcode(key), vendor="prusa", model=m, printer_nozzle=0.4).status
    own = {"MINI": ("MINIIS", "MINI"), "MK3.5": ("MK3.5",), "MK3.9": ("MK3.9",), "MK3.9S": ("MK3.9S",),
           "HT90": ("HT90",), "HT90 HT": ("HT90_HT",)}
    for model, keys in own.items():
        for key in keys:
            assert ok(key, model) == OK, (key, model)
            for other in set(own) - {model}:
                assert ok(key, other) == MISMATCH, (key, other)
    assert {models.form_family("prusa", m) for m in ("MINI", "MK3.5", "MK3.9", "MK3.9S")} == {"bedslinger"}
    assert models.display_model("MINIIS") == "Prusa MINI" and models.display_model("HT90_HT") == "Prusa HT90 HT"


def test_multi_material_and_raspberry_pi_models_are_not_offered():
    # Operator 2026-12-06: MMU3, INDX and MK3S/MK2.5 (PrusaLink on a Raspberry Pi) are not added yet.
    for key in ("MK4SMMU3", "COREONE_INDX4T", "COREONEMMU3", "MK3S", "MK2.5S"):
        assert models.model_for_key(key) is None, key


def test_gcode_keys_with_dots_and_empty_values_are_read_correctly(tmp_path):
    # Bug found 2026-12-06 with OrcaSlicer 2.5.3: M862.3 P "MK3.5" was read as "MK3".
    a = tmp_path / "a.gcode"
    a.write_text('M862.3 P "MK3.5" ; printer model check\n; filament_type = PLA\n; nozzle_diameter = 0.4\n'
                 "; printer_model = Prusa MK3.5\n", encoding="utf-8")
    p = read_profile(a, "a.gcode")
    assert p.printer_key == "MK3.5"
    assert check(p, vendor="prusa", model="MK3.5", printer_nozzle=0.4).status == OK
    # An empty "; printer_model =" must give an unknown model, not the text on the next line.
    b = tmp_path / "b.gcode"
    b.write_text("G28\n; filament_type = PLA\n; nozzle_diameter = 0.4\n; printer_model = \n; printer_notes = x\n",
                 encoding="utf-8")
    q = read_profile(b, "b.gcode")
    assert q.printer_key is None
    assert check(q, vendor="prusa", model="MK3.5", printer_nozzle=0.4).status == "UNKNOWN"


def test_slow_wifi_uploads_get_enough_time():
    # MK4S 2026-12-06: 0.8 KiB/s over Wi-Fi. 2.7 MB stopped at 135 s with the old limit (20 kB/s).
    from app.adapters.prusalink.adapter import upload_timeout_s
    size = 2_700_000
    assert upload_timeout_s(size) >= size / 1024 > 2600
    assert upload_timeout_s(10_000) == 120.0
