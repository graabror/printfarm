"""Error types in categories on the Statistics page (docs/features/statistics.md, operator 2026-12-21): the mapping
from code and English text, the routine prompts of a filament change, the grouping and the order."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.domain.error_categories import CATEGORIES, ROUTINE, category, is_routine, module
from app.domain.stats import compute_range
from app.web.app import create_app
from tests.conftest import login
from tests.test_stats import _app

T0 = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc).timestamp()

# The codes seen most on the live farm (Statistics, December 2026), with Bambu's English text.
OBSERVE = ('Please observe the nozzle. If the filament has been extruded, select "Continue"; if it is not, please push '
           'the filament forward slightly, and then select "Retry".')
SPAGHETTI = ("Spaghetti defects were detected by the AI Print Monitoring. Please check the quality of the printed model "
             "before continuing your print. Cleaning the build plate with detergent or drying the filament can "
             "effectively reduce the risk of spaghetti failure.")
EXT_RUN_OUT = "External filament has run out; please load a new filament."
RESISTANCE = ("Abnormal extrusion resistance was detected, and the extruder may be clogged. Please refer to the Assistant "
              'to resolve the issue. After troubleshooting, click "Resume" to continue the print job.')
FEED_PTFE = "Please feed filament into the PTFE tube until it can not be pushed any farther."


@pytest.mark.parametrize("code,text,want", [
    # the live top codes
    ("PRINT_ERROR_07FF_8007", OBSERVE, ROUTINE),
    ("PRINT_ERROR_0300_8003", SPAGHETTI, "quality"),
    ("PRINT_ERROR_07FF_8011", EXT_RUN_OUT, ROUTINE),
    ("PRINT_ERROR_0300_8002", RESISTANCE, "extruder"),
    ("PRINT_ERROR_07FF_C006", FEED_PTFE, ROUTINE),
    # routine prompts with a fault word further on stay routine; a run-out that went wrong is a fault
    ("PRINT_ERROR_07FF_C003", "Please pull out the filament on the spool holder. If this message persists, please "
                              "check to see if there is filament broken in the extruder.", ROUTINE),
    ("HMS_0700_2000_0002_0001", "AMS A Slot1 filament has run out, and purging the old filament went abnormally; "
                                "please check to see if filament is stuck in the toolhead.", "ams"),
    ("PRINT_ERROR_0700_8011", "AMS filament ran out. Please insert a new filament into the same AMS slot.", ROUTINE),
    # an AMS unit's code is about the AMS, whatever the filament words; the external spool follows the words
    ("PRINT_ERROR_0700_8006", "Unable to feed filament into the extruder. This could be due to entangled filament or "
                              "a stuck spool.", "ams"),
    ("PRINT_ERROR_07FF_8010", "Check if the external filament spool or filament is stuck.", "filament"),
    ("HMS_1806_2100_0002_0001", "AMS-HT G slot 2 feeder unit motor is stalled, cannot rotate the spool.", "ams"),
    ("HMS_0300_2000_0001_0001", "X-axis homing abnormal: please check if the toolhead is stuck or if the resistance "
                                "on the X-axis linear rail is too high.", "motion"),
    ("HMS_0300_2000_0001_0002", "Y axis homing abnormal: please check if the heatbed is stuck.", "motion"),
    ("PRINT_ERROR_0300_4004", "Task aborted because the front door or top cover is open.", "plate"),
    ("HMS_0300_3500_0002_0001", "The MC module cooling fan speed is slow. It may be stuck and need cleaning.",
     "temperature"),
    ("HMS_0C00_0100_0001_0001", "BirdsEye Camera is not certified, and camera-related functions are invalid.",
     "camera"),
    ("PRINT_ERROR_0501_4014", "Cloud access failed, which may be caused by network instability.", "system"),
    ("PRINT_ERROR_0300_8005", "Please place the paper required for Print Then Cut.", "other"),
    # no text: the module alone
    ("HMS_0700_6000_0002_0001", None, "ams"),
    ("HMS_07FF_2000_0002_0001", None, "filament"),
    ("HMS_0C00_0300_0003_0008", None, "camera"),
    ("HMS_0500_0600_0002_0070", None, "system"),
    ("HMS_1A00_0400_0002_0001", None, "extruder"),
    ("HMS_0300_0100_0001_0007", None, "other"),
    # PrusaLink and the simulator: the message
    ("PRUSALINK", "Filament runout", ROUTINE),
    ("PRUSALINK", "Thermal runaway", "temperature"),
    ("PRUSALINK", None, "other"),
    ("SIM_NOZZLE", "The nozzle may be clogged (simulated)", "extruder"),
    # Kvalitet N2
    ("PRINT_ERROR_0300_8022", "The heatbed may be obstructed while moving downward. Please clear any objects beneath "
                              "the heatbed and check for any resistance or jamming during its movement.", "motion"),
    ("PRINT_ERROR_0300_8022", "During subsequent printing, the heatbed may encounter resistance while lowering.",
     "motion"),
    ("PRINT_ERROR_0300_8046", "Foreign object detect timeout: please restart the printer.", "camera"),
    # foreign object detection that does not work is about the camera or the system, not a failed print (Kvalitet)
    ("HMS_0C00_0300_0002_0012", "Foreign object detection is not working. The Live View Camera needs calibration. "
                                'Please tap "Settings > Calibration" on the printer screen.', "camera"),
    ("HMS_0C00_0300_0002_0018", "Insufficient system memory was detected, and the foreign object detection function "
                                "was not working. Please restart the devices or update the firmware.", "system"),
    ("PRINT_ERROR_12FF_8007", 'Check nozzle. Select "Done" if filament was extruded, otherwise push filament forward '
                              'slightly and select "Retry".', ROUTINE),
    ("PRINT_ERROR_0500_8073", "The Live View Camera is obstructed. Please remove the obstruction.", "camera"),
])
def test_category(code, text, want):
    assert category(code, text) == want


def test_every_category_has_a_text_and_module_reads_bambu_codes_only():
    words = json.load(open("app/web/i18n/en.json", encoding="utf-8"))
    for key in CATEGORIES + (ROUTINE,):
        assert words.get(f"stats.errcat.{key}")
    assert (module("HMS_0700_6000_0002_0001"), module("PRINT_ERROR_07FF_8007"), module("0700_8010")) == ("07", "07", "07")
    assert module("PRUSALINK") is None and module("SIM-0300-0001") is None
    assert not is_routine("") and is_routine("Insert the filament until it can not be pushed any farther.")


def _err(db, at, pid, code, message=""):
    db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?,?,?,?,?,?)",
               (datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds"), "error", "printer", pid, code,
                json.dumps({"k": "log.ev.error_code", "p": {"code": code, "message": message}})))


TEXTS = {"PRINT_ERROR_07FF_8007": OBSERVE, "PRINT_ERROR_0300_8003": SPAGHETTI, "PRINT_ERROR_07FF_8011": EXT_RUN_OUT,
         "PRINT_ERROR_0300_8002": RESISTANCE, "HMS_0C00_0100_0001_0001": "BirdsEye Camera is not certified."}


def _fill(db):
    t = T0
    for code, pids in (("PRINT_ERROR_07FF_8007", "abcdef"), ("PRINT_ERROR_0300_8003", "abc"),
                       ("PRINT_ERROR_07FF_8011", "ab"), ("PRINT_ERROR_0300_8002", "a"),
                       ("HMS_0C00_0100_0001_0001", "de"), ("PRINT_ERROR_0300_400C", "abcdef")):  # the last: a cancel
        for p in pids:
            t += 60
            _err(db, t, p, code)
    for p, msg in (("pa", "Filament runout"), ("pa", "Thermal runaway"), ("pb", "Thermal runaway")):
        t += 60
        _err(db, t, p, "PRUSALINK", msg)
    return t


def test_grouping_and_order(services):
    db = services.auth.db
    end = _fill(db) + 60
    d = compute_range(db, end - 86400, end, text_for=lambda c, p: "OVERSATT" if c in TEXTS else None,
                rule_text_for=lambda c, p: TEXTS.get(c))
    groups = [(g["key"], g["n"], g["printers"], g["routine"]) for g in d["errors"]]
    # the faults by count (ties by key), the routine prompts last whatever their count; the cancel left out
    assert groups == [("quality", 3, 3, False), ("camera", 2, 2, False), ("temperature", 2, 2, False),
                      ("extruder", 1, 1, False), ("routine", 9, 7, True)]
    routine = d["errors"][-1]["rows"]
    # shown in the viewer's language, sorted by count; PrusaLink rows apart by message
    assert [(r["code"], r["text"], r["n"], r["printers"]) for r in routine] == [
        ("PRINT_ERROR_07FF_8007", "OVERSATT", 6, 6), ("PRINT_ERROR_07FF_8011", "OVERSATT", 2, 2),
        ("PRUSALINK", "Filament runout", 1, 1)]
    temp = next(g for g in d["errors"] if g["key"] == "temperature")["rows"]
    assert temp == [{"code": "PRUSALINK", "text": "Thermal runaway", "n": 2, "printers": 2}]


def test_page_folds_and_cookie(services):
    from app.features import Features
    Features(services.db).set("stats", True, "admin")
    db = services.auth.db
    import time
    now = time.time()
    _err(db, now - 600, "p1s", "PRINTING_ERROR_X")  # no text, no module: Other
    _err(db, now - 500, "p1s", "PRUSALINK", "Filament runout")
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        page = c.get("/stats?p=24h").text
        assert 'data-fold="other" open' in page and 'data-fold="routine">' in page  # faults open, routine folded
        assert "Routine: loading and changing filament (not faults)" in page
        assert page.index('data-fold="other"') < page.index('data-fold="routine"')
        assert 'data-fold="ams"' not in page  # an empty category is not shown
        c.cookies.set("pf-stats-fold", "routine:o/other:c/bogus:o/x\"y:o", path="/stats")
        page = c.get("/stats?p=24h").text
        assert 'data-fold="other">' in page and 'data-fold="routine" open' in page
        assert "PRINTING_<wbr>ERROR_<wbr>X" in page  # a code without text breaks after an underscore only


@pytest.mark.parametrize("code,want", [
    # Without imported texts (a new installation, Kvalitet L2): the routine prompts by their code, the live top fault
    ("PRINT_ERROR_07FF_8007", ROUTINE), ("PRINT_ERROR_07FF_8011", ROUTINE), ("PRINT_ERROR_07FF_C006", ROUTINE),
    ("PRINT_ERROR_07FE_8003", ROUTINE), ("PRINT_ERROR_07FD_C00A", ROUTINE), ("PRINT_ERROR_07FF_8030", ROUTINE),
    ("PRINT_ERROR_0700_8011", ROUTINE), ("PRINT_ERROR_0702_801A", ROUTINE),
    ("PRINT_ERROR_12FF_8007", ROUTINE), ("PRINT_ERROR_18FF_C006", ROUTINE), ("PRINT_ERROR_1800_801A", ROUTINE),
    ("PRINT_ERROR_0300_8046", "camera"),
    ("PRINT_ERROR_0300_8003", "quality"),
    ("PRINT_ERROR_07FF_8010", "filament"), ("PRINT_ERROR_0700_8006", "ams"),  # not routine: by the module
    ("HMS_07FF_8007_0001_0001", "filament"),  # the table is for print errors only
])
def test_without_texts(code, want):
    assert category(code, None) == want


def test_families_are_the_last_guess_before_other():
    assert category("HMS_0300_1234_0001_0001", None, ("motion", "fan")) == "motion"
    assert category("HMS_0300_1234_0001_0001", None, ("lidar",)) == "camera"
    assert category("HMS_0300_1234_0001_0001", None, ()) == "other"
    assert category("HMS_0C00_1234_0001_0001", None, ("motion",)) == "camera"  # the module goes first
    assert category("HMS_0300_1234_0001_0001", "Y axis homing abnormal.", ("fan",)) == "motion"  # the text goes first


def test_empty_hms_catalog(services):
    """A new installation: no texts imported, so families() finds nothing either; the codes still land right."""
    from app.hms import HmsCatalog
    hms = HmsCatalog(services.auth.db)
    db = services.auth.db
    end = _fill(db) + 60
    d = compute_range(db, end - 86400, end, text_for=lambda c, p: hms.text(c, "en"),
                      families_for=lambda c, p: hms.families(c))
    got = {g["key"]: sorted(r["code"] for r in g["rows"]) for g in d["errors"]}
    assert got["routine"] == ["PRINT_ERROR_07FF_8007", "PRINT_ERROR_07FF_8011", "PRUSALINK"]
    assert got["quality"] == ["PRINT_ERROR_0300_8003"] and got["camera"] == ["HMS_0C00_0100_0001_0001"]
    assert got["other"] == ["PRINT_ERROR_0300_8002"]  # nothing to go on: no text, no module, no neighbours


def test_long_categories_are_cut_and_numbers_do_not_make_rows(services):
    """Kvalitet L1: 3000 PrusaLink messages that differ only in their numbers are one row, and a category shows at
    most ERROR_ROWS rows, then one line for the rest."""
    from app.domain.stats import ERROR_ROWS
    db = services.auth.db
    t = T0
    for i in range(300):
        t += 1
        _err(db, t, f"p{i % 7}", "PRUSALINK", f"Nozzle temperature {200 + i / 10:.1f} too high")
    for i in range(ERROR_ROWS + 5):
        for _ in range(ERROR_ROWS + 5 - i):  # so the order is known: the first code most often
            t += 1
            _err(db, t, "pz", f"PRINT_ERROR_0C00_{i:04X}")
    d = compute_range(db, t - 86400, t + 1, text_for=lambda c, p: None)
    temp = next(g for g in d["errors"] if g["key"] == "extruder")  # "nozzle"
    assert temp["rows"] == [{"code": "PRUSALINK", "text": "Nozzle temperature 229.9 too high", "n": 300, "printers": 7}]
    assert temp["more"] is None
    cam = next(g for g in d["errors"] if g["key"] == "camera")
    assert len(cam["rows"]) == ERROR_ROWS and cam["rows"][0]["code"] == "PRINT_ERROR_0C00_0000"
    assert cam["more"] == {"codes": 5, "n": 5 + 4 + 3 + 2 + 1, "printers": 1}
    assert cam["n"] == sum(range(1, ERROR_ROWS + 6))
