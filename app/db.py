"""SQLite layer. One connection, protected by a lock; the volume is small."""
from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Generic, Iterable, List, Optional, TypeVar, Union

T = TypeVar("T")

# A migration is SQL; _migrate runs it through _guarded (an ADD COLUMN for a column already there is left out).
SCHEMA: List[str] = [
    # versjon 1
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        pw_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('viewer','operator','admin')),
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf TEXT NOT NULL,
        expires_at REAL NOT NULL
    );
    CREATE TABLE printers (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        vendor TEXT NOT NULL CHECK (vendor IN ('bambu','prusa')),
        model TEXT NOT NULL,
        transport TEXT NOT NULL CHECK (transport IN ('bambu_lan','prusalink')),
        host TEXT NOT NULL,
        serial TEXT,
        stale_after_s REAL,
        cert_fingerprint TEXT,
        enabled INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE printer_secrets (
        printer_id TEXT PRIMARY KEY REFERENCES printers(id) ON DELETE CASCADE,
        blob BLOB NOT NULL
    );
    CREATE TABLE printer_firmware (
        printer_id TEXT NOT NULL REFERENCES printers(id) ON DELETE CASCADE,
        firmware TEXT NOT NULL,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        PRIMARY KEY (printer_id, firmware)
    );
    CREATE TABLE audit_log (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        actor TEXT,
        action TEXT NOT NULL,
        target TEXT,
        detail TEXT
    );
    """,
    # version 2: files, jobs and feeder setup (milestone 3)
    """
    ALTER TABLE printers ADD COLUMN feeder TEXT;
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY,
        printer_id TEXT NOT NULL,
        printer_name TEXT NOT NULL,
        printer_model TEXT NOT NULL,
        original_name TEXT NOT NULL,
        stored_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size INTEGER NOT NULL,
        material TEXT NOT NULL,
        profile TEXT NOT NULL,
        verdict TEXT NOT NULL,
        verdict_reasons TEXT NOT NULL,
        marker TEXT NOT NULL UNIQUE,
        remote_name TEXT NOT NULL,
        remote TEXT,
        state TEXT NOT NULL,
        detail TEXT,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX jobs_printer ON jobs(printer_id, id);
    -- Én aktiv startforespørsel per skriver, håndhevet av databasen (siste skranke mot dobbeltklikk).
    CREATE UNIQUE INDEX jobs_one_active_start ON jobs(printer_id)
        WHERE state IN ('START_REQUESTED', 'START_ACKED', 'START_UNCERTAIN');
    CREATE TABLE job_events (
        id INTEGER PRIMARY KEY,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        at TEXT NOT NULL,
        state TEXT NOT NULL,
        actor TEXT,
        detail TEXT
    );
    """,
    # version 3: racks, placement, texts, HMS and plate cleared (milestone A)
    """
    CREATE TABLE racks (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        sort INTEGER NOT NULL DEFAULT 0,
        cols INTEGER,
        require_plate_clear INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    ALTER TABLE printers ADD COLUMN rack_id TEXT REFERENCES racks(id) ON DELETE SET NULL;
    ALTER TABLE printers ADD COLUMN position INTEGER;
    ALTER TABLE printers ADD COLUMN short_name TEXT;
    CREATE TABLE translation_overrides (
        lang TEXT NOT NULL,
        key TEXT NOT NULL,
        text TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        updated_by TEXT,
        PRIMARY KEY (lang, key)
    );
    CREATE TABLE hms_texts (
        code TEXT NOT NULL,
        lang TEXT NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (code, lang)
    );
    CREATE TABLE hms_imports (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        actor TEXT,
        source TEXT NOT NULL,
        files INTEGER NOT NULL,
        codes INTEGER NOT NULL,
        version TEXT
    );
    CREATE TABLE plate_status (
        printer_id TEXT PRIMARY KEY,
        needs_clear INTEGER NOT NULL DEFAULT 0,
        finished_job TEXT,
        finished_at TEXT,
        cleared_at TEXT,
        cleared_by TEXT
    );
    ALTER TABLE audit_log ADD COLUMN device TEXT;
    ALTER TABLE audit_log ADD COLUMN origin TEXT;
    """,
    # version 4: read only per printer, a note on the job on a stop after the start (milestone B)
    """
    ALTER TABLE printers ADD COLUMN read_only INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE jobs ADD COLUMN note TEXT;
    """,
    # version 5: the feeder actually used at the start (chosen automatically from the loaded filament)
    """
    ALTER TABLE jobs ADD COLUMN feeder TEXT;
    """,
    # version 6: file archive with folders; the job points to the archive file (milestone C, part 1)
    """
    CREATE TABLE folders (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        parent_id INTEGER REFERENCES folders(id) ON DELETE RESTRICT,
        created_at TEXT NOT NULL
    );
    CREATE TABLE files (
        id INTEGER PRIMARY KEY,
        sha256 TEXT NOT NULL UNIQUE,
        size INTEGER NOT NULL,
        original_name TEXT NOT NULL,
        stored_path TEXT NOT NULL,
        profile TEXT NOT NULL,
        thumb_path TEXT,
        folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX files_folder ON files(folder_id, id);
    ALTER TABLE jobs ADD COLUMN file_id INTEGER REFERENCES files(id) ON DELETE SET NULL;
    CREATE INDEX jobs_file ON jobs(file_id);
    """,
    # version 7: trash in the archive (deleted files can be restored until it is emptied)
    """
    ALTER TABLE files ADD COLUMN deleted_at TEXT;
    """,
    # version 8: multi-start (operations), start queue and settings for the start rules (milestone C, part 2)
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        updated_by TEXT
    );
    CREATE TABLE operations (
        id INTEGER PRIMARY KEY,
        file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
        plate_mode TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        cancelled_at TEXT
    );
    ALTER TABLE jobs ADD COLUMN operation_id INTEGER REFERENCES operations(id) ON DELETE SET NULL;
    ALTER TABLE jobs ADD COLUMN queued_at TEXT;
    ALTER TABLE jobs ADD COLUMN queued_by TEXT;
    CREATE INDEX jobs_queued ON jobs(queued_at) WHERE queued_at IS NOT NULL;
    CREATE INDEX jobs_operation ON jobs(operation_id);
    """,
    # version 9: job outcome, hold/release and print queues (milestone C, part 3)
    """
    ALTER TABLE jobs ADD COLUMN outcome TEXT;
    ALTER TABLE jobs ADD COLUMN ended_at TEXT;
    ALTER TABLE jobs ADD COLUMN released_by TEXT;
    ALTER TABLE jobs ADD COLUMN force_by TEXT;
    ALTER TABLE jobs ADD COLUMN queue_item_id INTEGER;
    CREATE TABLE print_queues (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        scope_type TEXT NOT NULL,
        scope_value TEXT NOT NULL,
        auto_start INTEGER NOT NULL DEFAULT 0,
        wait_min REAL NOT NULL DEFAULT 5,
        wait_signal INTEGER NOT NULL DEFAULT 0,
        paused INTEGER NOT NULL DEFAULT 0,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE queue_items (
        id INTEGER PRIMARY KEY,
        queue_id INTEGER NOT NULL REFERENCES print_queues(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL REFERENCES files(id),
        copies INTEGER NOT NULL,
        sort INTEGER NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        removed_at TEXT
    );
    CREATE INDEX jobs_queue_item ON jobs(queue_item_id);
    """,
    # version 10: log of printer changes and app errors (job events are read from job_events)
    """
    CREATE TABLE event_log (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        level TEXT NOT NULL,
        source TEXT NOT NULL,
        printer_id TEXT,
        code TEXT,
        detail TEXT NOT NULL
    );
    CREATE INDEX event_log_at ON event_log(at);
    CREATE INDEX event_log_printer ON event_log(printer_id, at);
    """,
    # version 11: cancel from the app (docs/features/tiles-and-control.md), so the outcome becomes CANCELLED and not FAILED
    """
    ALTER TABLE jobs ADD COLUMN stop_requested_by TEXT;
    ALTER TABLE jobs ADD COLUMN stop_requested_at TEXT;
    """,
    # version 12: "check the plate" after a print that stopped without finishing (cancelled or failed)
    """
    ALTER TABLE plate_status ADD COLUMN needs_check INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE plate_status ADD COLUMN stopped_job TEXT;
    ALTER TABLE plate_status ADD COLUMN stopped_at TEXT;
    """,
    # version 13: feedback from the users (roadmap, before the user beta item 3)
    """
    CREATE TABLE feedback (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        text TEXT NOT NULL,
        page TEXT NOT NULL,
        app_version TEXT NOT NULL,
        client TEXT NOT NULL,
        printers TEXT NOT NULL,
        app_errors TEXT NOT NULL,
        screenshot TEXT,
        created_by TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'new',
        exported_at TEXT,
        done_by TEXT
    );
    CREATE INDEX feedback_status ON feedback(status, id);
    """,
    # version 14: hidden jobs (clean-up of the job list; the jobs are kept for statistics and the log)
    """
    ALTER TABLE jobs ADD COLUMN hidden_at TEXT;
    ALTER TABLE jobs ADD COLUMN hidden_by TEXT;
    CREATE INDEX jobs_hidden ON jobs(hidden_at);
    """,
    # version 15: "To maintenance" per printer (P1). The history is kept in event_log.
    """
    CREATE TABLE printer_maintenance (
        printer_id TEXT PRIMARY KEY,
        since TEXT NOT NULL,
        by_user TEXT NOT NULL
    );
    """,
    # version 16: firmware (P6): approved version per model and locally uploaded files
    """
    CREATE TABLE firmware_approved (
        model TEXT PRIMARY KEY,
        version TEXT NOT NULL,
        by_user TEXT NOT NULL,
        at TEXT NOT NULL
    );
    CREATE TABLE firmware_files (
        id INTEGER PRIMARY KEY,
        model TEXT NOT NULL,
        version TEXT NOT NULL,
        name TEXT NOT NULL,
        stored TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        size INTEGER NOT NULL,
        uploaded_by TEXT NOT NULL,
        at TEXT NOT NULL
    );
    CREATE INDEX firmware_files_model ON firmware_files(model, id);
    """,
    # version 17: safety alarms (P4): stay until an operator acknowledges
    """
    CREATE TABLE safety_alarms (
        id INTEGER PRIMARY KEY,
        printer_id TEXT NOT NULL,
        at TEXT NOT NULL,
        detail TEXT NOT NULL,
        action TEXT,
        acked_at TEXT,
        acked_by TEXT
    );
    CREATE INDEX safety_alarms_open ON safety_alarms(acked_at, printer_id);
    """,
    # version 18: power relays (P4b). "Cut power on alarm" is off until the relay has been tested physically.
    """
    CREATE TABLE power_relays (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        host TEXT NOT NULL,
        channel INTEGER NOT NULL DEFAULT 0,
        printer_id TEXT,
        rack_id TEXT,
        input_id INTEGER,
        secret BLOB,
        cut_on_alarm INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    );
    ALTER TABLE safety_alarms ADD COLUMN power_cut TEXT;
    """,
    # version 19: background queue (docs/features/queue-and-start.md). Requests replace queues and queue lines. A copy is
    # owed until a job for it ended FINISHED. Holds per printer survive a restart.
    """
    CREATE TABLE print_requests (
        id INTEGER PRIMARY KEY,
        file_id INTEGER NOT NULL REFERENCES files(id),
        kind TEXT NOT NULL,
        printers TEXT NOT NULL DEFAULT '[]',
        model TEXT,
        racks TEXT NOT NULL DEFAULT '[]',
        copies INTEGER NOT NULL,
        sort INTEGER NOT NULL,
        source TEXT NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        cancelled_at TEXT,
        cancelled_by TEXT
    );
    ALTER TABLE jobs ADD COLUMN request_id INTEGER;
    ALTER TABLE jobs ADD COLUMN return_reason TEXT;
    CREATE INDEX jobs_request ON jobs(request_id);
    CREATE TABLE printer_holds (
        printer_id TEXT PRIMARY KEY,
        reason TEXT NOT NULL,
        since TEXT NOT NULL
    );
    """,
    # version 20: multi-start with its own batches (operator 2026-11-25). Chosen on the plate confirmation,
    # replaces the batch rule in the start rules for the jobs in the operation. NULL = the start rules apply.
    """
    ALTER TABLE operations ADD COLUMN batch_n INTEGER;
    ALTER TABLE operations ADD COLUMN batch_gap_min REAL;
    """,
    # version 21: indexes from the review 2026-11-25. The log page sorts job events by time (finding 34), and
    # the background queue looks for open jobs from requests every second (finding 36). Additions only.
    """
    CREATE INDEX IF NOT EXISTS job_events_at ON job_events(at);
    CREATE INDEX IF NOT EXISTS jobs_open_request ON jobs(state) WHERE outcome IS NULL AND request_id IS NOT NULL;
    ALTER TABLE jobs ADD COLUMN unqueue_reason TEXT;
    """,
    # version 22: automatic slicing (docs/features/slicing.md). A sliced file can have a source file and its
    # slicing setup. Slicing jobs are tracked in their own table, so status and errors survive a restart.
    """
    ALTER TABLE files ADD COLUMN source_id INTEGER REFERENCES files(id);
    ALTER TABLE files ADD COLUMN slice_info TEXT;
    CREATE INDEX files_source ON files(source_id);
    CREATE TABLE slice_jobs (
        id INTEGER PRIMARY KEY,
        source_id INTEGER NOT NULL REFERENCES files(id),
        model TEXT NOT NULL,
        nozzle REAL NOT NULL,
        material TEXT NOT NULL,
        printer_profile TEXT NOT NULL,
        process_profile TEXT,
        filament_profile TEXT NOT NULL,
        keep_project INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL,
        remote_id TEXT,
        result_id INTEGER REFERENCES files(id),
        error TEXT,
        detail TEXT,
        request_id INTEGER,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX slice_jobs_open ON slice_jobs(state) WHERE state IN ('queued', 'sent', 'slicing');
    CREATE INDEX slice_jobs_source ON slice_jobs(source_id, id);
    ALTER TABLE print_requests ADD COLUMN material TEXT;
    """,
    # 23: K12 operating hours per printer. The app counts the time the printer prints; the starting value is
    # entered by hand.
    """
    CREATE TABLE printer_hours (
        printer_id TEXT PRIMARY KEY,
        counted_s REAL NOT NULL DEFAULT 0,
        base_hours REAL,
        since TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    """,
    # 24: beta test. An answer to a test is stored as feedback with the test's id and result.
    """
    ALTER TABLE feedback ADD COLUMN test_id TEXT;
    ALTER TABLE feedback ADD COLUMN result TEXT;
    CREATE INDEX feedback_test ON feedback(test_id, id) WHERE test_id IS NOT NULL;
    """,
    # 25: acknowledgement of feedback (received by the developers or exported by the user themselves), and own
    # reports per user or device. Acknowledged ones are deleted after a number of days (Settings › Feedback).
    """
    ALTER TABLE feedback ADD COLUMN receipt TEXT;
    CREATE INDEX feedback_by ON feedback(created_by, id);
    CREATE INDEX feedback_exported ON feedback(exported_at) WHERE exported_at IS NOT NULL;
    """,
    # "Plate cleared" after a finished job from outside: the name of the job that was released (beta reports
    # #14–#16, 2026-11-27)
    """
    ALTER TABLE plate_status ADD COLUMN foreign_cleared TEXT;
    -- Bambu-feiltekster per modell (betarapport #17): hms_texts er felles tekster (lik på alle modellfilene),
    -- hms_device_texts er teksten for én modell (endelsen i hms_<språk>_<enhet>.json = starten på serienummeret).
    CREATE TABLE hms_device_texts (
        code TEXT NOT NULL,
        lang TEXT NOT NULL,
        device TEXT NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (code, lang, device)
    );
    ALTER TABLE hms_imports ADD COLUMN devices TEXT;
    """,
    # 27: the queue as a safety net (docs/features/queue-and-start.md). "Send anyway" after the warning that the
    # printer is not ready: who overrode the error code, material or nozzle, on the send and on the job it
    # gave.
    """
    ALTER TABLE print_requests ADD COLUMN override_by TEXT;
    ALTER TABLE jobs ADD COLUMN override_by TEXT;
    """,
    # 28: Files and the print dialog (docs/features/queue-and-start.md). Versions: files for the same part have
    # the same group_id (the id of the first). Material override: the material the printer's slots are to be
    # matched against instead of the one the file states.
    """
    ALTER TABLE files ADD COLUMN group_id INTEGER;
    CREATE INDEX files_group ON files(group_id) WHERE group_id IS NOT NULL;
    ALTER TABLE jobs ADD COLUMN material_override TEXT;
    """,
    # 29: Statistics (docs/features/statistics.md). One row per print the app saw, also those started
    # outside the app. outcome: FINISHED, FAILED (error code from the printer) or CANCELLED (stopped without
    # an error). source: live (recorded while it happened, with the job name) or log (built from the event
    # log, without the job name).
    """
    CREATE TABLE prints (
        id INTEGER PRIMARY KEY,
        printer_id TEXT NOT NULL,
        printer_name TEXT NOT NULL,
        model TEXT NOT NULL,
        job_name TEXT,
        started_at TEXT,
        ended_at TEXT NOT NULL,
        outcome TEXT NOT NULL CHECK (outcome IN ('FINISHED', 'FAILED', 'CANCELLED')),
        error_codes TEXT NOT NULL DEFAULT '[]',
        job_id INTEGER,
        source TEXT NOT NULL DEFAULT 'live' CHECK (source IN ('live', 'log'))
    );
    CREATE INDEX prints_ended ON prints(ended_at);
    CREATE INDEX prints_printer ON prints(printer_id, ended_at);
    """,
    # 30: Stock (docs/features/stock.md, L1). Items (filament now, spare parts in L2) per location, counted in
    # whole units. The stock changes only together with a row in stock_moves (the same transaction). The
    # history has the names as they were, so it tolerates items and locations being deleted or renamed.
    """
    CREATE TABLE stock_locations (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        sort INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO stock_locations (name) VALUES ('Hovedlager');
    CREATE TABLE stock_items (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('filament', 'part')),
        maker TEXT NOT NULL DEFAULT '',
        material TEXT NOT NULL DEFAULT '',
        color_name TEXT NOT NULL DEFAULT '',
        color_hex TEXT,
        spool_g INTEGER,
        name TEXT NOT NULL DEFAULT '',
        part_no TEXT,
        fits TEXT,
        note TEXT,
        low_below INTEGER CHECK (low_below IS NULL OR low_below >= 0),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX stock_filament_key ON stock_items(lower(maker), lower(material), lower(color_name), spool_g)
        WHERE kind = 'filament';
    CREATE TABLE stock_levels (
        item_id INTEGER NOT NULL REFERENCES stock_items(id) ON DELETE CASCADE,
        location_id INTEGER NOT NULL REFERENCES stock_locations(id),
        qty INTEGER NOT NULL CHECK (qty >= 0),
        PRIMARY KEY (item_id, location_id)
    );
    CREATE TABLE stock_moves (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        user TEXT NOT NULL,
        item_id INTEGER NOT NULL,
        item_text TEXT NOT NULL,
        from_name TEXT,
        to_name TEXT,
        from_loc INTEGER,
        to_loc INTEGER,
        qty INTEGER NOT NULL CHECK (qty > 0),
        kind TEXT NOT NULL CHECK (kind IN ('in', 'out', 'move', 'fix', 'undo')),
        reason TEXT,
        undo_of INTEGER,
        undone INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX stock_moves_at ON stock_moves(at);
    """,
    # 31: Multi-filament (docs/features/multi-filament.md, F2). The mapping filament → slot as a JSON list
    # (app/domain/slots.py): on the send (chosen in the print dialog) and on the job (used at the start).
    """
    ALTER TABLE print_requests ADD COLUMN slots TEXT;
    ALTER TABLE jobs ADD COLUMN slots TEXT;
    """,
    # 32: Sliced by hand (docs/design/manual-slicing.md, A2–A3): who uploaded the file for a failed slice
    # job, and when. NULL = sliced by the app.
    """
    ALTER TABLE slice_jobs ADD COLUMN manual_by TEXT;
    ALTER TABLE slice_jobs ADD COLUMN manual_at TEXT;
    """,
    # 33: The job name the printer showed when a job was put in the start queue ('' = none, NULL = queued
    # before this column). Kept so a restart of the app does not forget it: another name afterwards means the
    # printer has printed something else, and the plate must be confirmed again.
    """
    ALTER TABLE jobs ADD COLUMN queued_name TEXT;
    """,
    # 34: The level (shelf) a printer stands on in its rack, 1 = the bottom one (operator 2026-12-07). NULL =
    # the rack has no levels set, and is laid out by its column count as before. ``position`` is then the
    # order within the level.
    """
    ALTER TABLE printers ADD COLUMN level INTEGER;
    """,
    # 35: record a timelapse on this send (Bambu). Off unless the operator ticks it in the print dialog.
    """
    ALTER TABLE print_requests ADD COLUMN timelapse INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE jobs ADD COLUMN timelapse INTEGER NOT NULL DEFAULT 0;
    """,
    # 36: rows of racks (operator 2026-12-07). Optional: used only when "Rows" is switched on under Settings ›
    # Features. A rack stands in at most one row, at a place in it. The membership is its own table and not a
    # column on racks, so the simulator's racks (in memory, id "sim:<name>") can stand in rows too.
    """
    CREATE TABLE rack_rows (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        sort INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE rack_row_members (
        rack_id TEXT PRIMARY KEY,
        row_id TEXT NOT NULL REFERENCES rack_rows(id) ON DELETE CASCADE,
        sort INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX rack_row_members_row ON rack_row_members(row_id, sort);
    """,
    # 37: A request whose copies have all started is closed, and is never read again by the queue. Before,
    # every round of the queue went through every request ever made (measured 2026-12-07: 8 s a round with
    # 220 000 finished requests). A request is closed when as many jobs have started as it has copies and
    # none is on its way; a started job never leaves that state, so a closed request stays closed.
    """
    ALTER TABLE print_requests ADD COLUMN closed_at TEXT;
    UPDATE print_requests SET closed_at = COALESCE(
            (SELECT MAX(updated_at) FROM jobs WHERE jobs.request_id = print_requests.id), created_at)
        WHERE cancelled_at IS NULL
          AND (SELECT COUNT(*) FROM jobs WHERE jobs.request_id = print_requests.id AND state = 'START_OBSERVED') >= copies
          AND NOT EXISTS (SELECT 1 FROM jobs WHERE jobs.request_id = print_requests.id AND outcome IS NULL
                          AND state IN ('VALIDATED', 'UPLOADING', 'UPLOADED', 'START_REQUESTED', 'START_ACKED',
                                        'START_UNCERTAIN'));
    CREATE INDEX print_requests_open ON print_requests(sort, id) WHERE cancelled_at IS NULL AND closed_at IS NULL;
    -- The events of one job (the Jobs page reads them per row): without this, every read went through every
    -- event of every job (32 ms a job with 1.1 million events).
    CREATE INDEX job_events_job ON job_events(job_id, id);
    -- What a printer has on its way. The tiles ask this for every printer; before, each question read every
    -- job the printer has ever had.
    CREATE INDEX jobs_printer_state ON jobs(printer_id, state, id);
    CREATE INDEX jobs_unsettled ON jobs(printer_id, state) WHERE outcome IS NULL;
    """,
    # 38: "Printed n times" on the Files page counts the finished jobs per file. With a year of jobs the count
    # read every job on every visit (0.09 s with 220 000 jobs); this index holds just what is counted.
    """
    CREATE INDEX jobs_file_finished ON jobs(file_id) WHERE outcome = 'FINISHED' AND file_id IS NOT NULL;
    """,
    # 39: the keys OrcaSlicer on a PC sends files with (docs/features/slicer-link.md). One key per person, and
    # only its hash is stored: the key itself is shown once, when it is made.
    """
    CREATE TABLE host_keys (
        username TEXT PRIMARY KEY,
        key_hash TEXT NOT NULL UNIQUE,
        hint TEXT NOT NULL,
        created_at TEXT NOT NULL,
        last_used_at TEXT
    );
    """,
    # 40: a key stays the same and stays readable on its page until someone revokes it (operator 2026-12-07:
    # several PCs and several operators use the same key). The key is kept sealed with the installation's own
    # key, as the printers' access codes are; the hash is still what a request is checked against.
    """
    ALTER TABLE host_keys ADD COLUMN key_sealed BLOB;
    """,
    # 41: projects (docs/features/projects.md, design in docs/design/projects.md). A project is one order: parts
    # with a target count, one approved file per printer type, printers given to it or shared in the pool. A
    # ready printer pulls one ordinary send at a time; a plate is the job that send makes, and the operator's
    # verdict on it (Accepted / Rejected) is what counts. No foreign key from a plate to its job or file: jobs
    # can be deleted from the Jobs page and files purged from the trash, and the plate log must stay. The files
    # live in the archive under projects/<reference or name>/<part>; the folders follow a rename.
    """
    CREATE TABLE projects (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        reference TEXT NOT NULL DEFAULT '',
        note TEXT NOT NULL DEFAULT '',
        priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('high', 'medium', 'low')),
        state TEXT NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'active', 'paused', 'done', 'cancelled')),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        activated_at TEXT,
        started_at TEXT,
        finished_at TEXT,
        cancelled_by TEXT,
        cancelled_at TEXT,
        copied_from INTEGER,
        folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL
    );
    CREATE INDEX projects_state ON projects(state);
    CREATE TABLE project_waits (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        waits_for INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        PRIMARY KEY (project_id, waits_for)
    );
    CREATE TABLE project_parts (
        id INTEGER PRIMARY KEY,
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        target INTEGER NOT NULL CHECK (target BETWEEN 1 AND 1000000),
        paused INTEGER NOT NULL DEFAULT 0,
        sort INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        folder_id INTEGER REFERENCES folders(id) ON DELETE SET NULL
    );
    CREATE INDEX project_parts_project ON project_parts(project_id, sort);
    CREATE TABLE project_files (
        id INTEGER PRIMARY KEY,
        part_id INTEGER NOT NULL REFERENCES project_parts(id) ON DELETE CASCADE,
        file_id INTEGER NOT NULL,
        printer_key TEXT,
        nozzle REAL,
        state TEXT NOT NULL CHECK (state IN ('awaiting', 'approved', 'retired')),
        parts_per_plate INTEGER CHECK (parts_per_plate IS NULL OR parts_per_plate BETWEEN 1 AND 10000),
        version INTEGER NOT NULL DEFAULT 1,
        added_by TEXT NOT NULL,
        added_at TEXT NOT NULL,
        approved_by TEXT,
        approved_at TEXT,
        locked_at TEXT,
        retired_at TEXT
    );
    CREATE INDEX project_files_part ON project_files(part_id, state);
    CREATE INDEX project_files_file ON project_files(file_id);
    CREATE TABLE project_printers (
        id INTEGER PRIMARY KEY,
        project_id INTEGER REFERENCES projects(id) ON DELETE CASCADE,
        scope TEXT NOT NULL CHECK (scope IN ('row', 'rack', 'printer')),
        ref TEXT NOT NULL,
        added_by TEXT NOT NULL,
        added_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX project_printers_one ON project_printers(COALESCE(project_id, 0), scope, ref);
    CREATE TABLE printer_ready (
        printer_id TEXT PRIMARY KEY,
        since TEXT NOT NULL,
        by TEXT NOT NULL,
        undo_until TEXT NOT NULL,
        after_job INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE project_plates (
        job_id INTEGER PRIMARY KEY,
        part_id INTEGER NOT NULL REFERENCES project_parts(id),
        project_file_id INTEGER NOT NULL REFERENCES project_files(id),
        printer_id TEXT NOT NULL,
        printer_name TEXT NOT NULL,
        file_name TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        parts_per_plate INTEGER NOT NULL,
        sent_at TEXT NOT NULL,
        started_at TEXT,
        ended_at TEXT,
        verdict TEXT CHECK (verdict IN ('accepted', 'rejected')),
        verdict_auto INTEGER NOT NULL DEFAULT 0,
        verdict_by TEXT,
        verdict_at TEXT,
        cleared_by TEXT,
        cleared_at TEXT,
        corrected_by TEXT,
        corrected_at TEXT
    );
    CREATE INDEX project_plates_part ON project_plates(part_id, verdict);
    CREATE INDEX project_plates_uncleared ON project_plates(printer_id) WHERE cleared_at IS NULL;
    CREATE TABLE project_adjustments (
        id INTEGER PRIMARY KEY,
        part_id INTEGER NOT NULL REFERENCES project_parts(id) ON DELETE CASCADE,
        delta INTEGER NOT NULL CHECK (delta <> 0),
        reason TEXT NOT NULL,
        by TEXT NOT NULL,
        at TEXT NOT NULL
    );
    CREATE INDEX project_adjustments_part ON project_adjustments(part_id);
    CREATE TABLE project_block_resets (
        part_id INTEGER NOT NULL REFERENCES project_parts(id) ON DELETE CASCADE,
        printer_id TEXT NOT NULL,
        at TEXT NOT NULL,
        by TEXT NOT NULL,
        PRIMARY KEY (part_id, printer_id)
    );
    ALTER TABLE print_requests ADD COLUMN project_file_id INTEGER;
    CREATE INDEX print_requests_project ON print_requests(project_file_id)
        WHERE project_file_id IS NOT NULL AND cancelled_at IS NULL AND closed_at IS NULL;
    """,
    # 42: projects phase 2 (docs/design/projects.md): a part's source file and material for automatic slicing,
    # the slice jobs made for a part, and on a project file where it came from and the parts per plate the file
    # itself suggests (its object count).
    """
    ALTER TABLE project_parts ADD COLUMN material TEXT;
    ALTER TABLE project_parts ADD COLUMN source_file_id INTEGER;
    ALTER TABLE project_files ADD COLUMN slice_job_id INTEGER;
    ALTER TABLE project_files ADD COLUMN suggested_per_plate INTEGER;
    CREATE TABLE project_slices (
        slice_job_id INTEGER PRIMARY KEY,
        part_id INTEGER NOT NULL REFERENCES project_parts(id) ON DELETE CASCADE,
        printer_key TEXT NOT NULL,
        nozzle REAL NOT NULL,
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX project_slices_part ON project_slices(part_id, printer_key, nozzle);
    """,
    # 43: the last contact with each printer, kept across restarts so a tile can say when the printer was last
    # seen instead of "Never connected" (2026-12-08). Only for display. No foreign key: simulated printers from
    # the fleet file are not in the printers table.
    """
    CREATE TABLE printer_seen (
        printer_id TEXT PRIMARY KEY,
        at TEXT NOT NULL
    );
    """,
    # 44: a part's own process profile (docs/features/projects.md, "Slicer settings"). On the part the name the
    # operator chose; on a slice job the profile whose settings were carried over to the printer type's own
    # process profile. Both empty = the defaults from Settings > Slicing, as before.
    """
    ALTER TABLE project_parts ADD COLUMN process_profile TEXT;
    ALTER TABLE slice_jobs ADD COLUMN process_from TEXT;
    """,
    # 45: a part's own process profile per printer type, over the part's profile (docs/features/projects.md,
    # "Slicer settings", the tick "Own profile per printer type"). No row = the part's profile, carried over.
    """
    CREATE TABLE project_part_processes (
        part_id INTEGER NOT NULL REFERENCES project_parts(id) ON DELETE CASCADE,
        printer_key TEXT NOT NULL,
        nozzle REAL NOT NULL,
        profile TEXT NOT NULL,
        PRIMARY KEY (part_id, printer_key, nozzle)
    );
    """,
    # 46: what the printer showed when it was cleared for projects (code review 2026-12-08): the name of the ended
    # job on it ("" = no ended job; NULL = the printer does not say). A different ended job seen later means it
    # printed while the app did not see it, so the ready flag goes and nothing is pulled onto a full plate.
    """
    ALTER TABLE printer_ready ADD COLUMN ended_job TEXT;
    """,
    # 47: print quality (docs/features/slicing.md, "Print quality"): the intent (standard, fine, strong, fast;
    # NULL = the printer type's default from Settings > Slicing) and the user's own numbers ("Adjust", JSON), on
    # a project part and on a slice job. On a slice job also what was sent to the slicing service on top of the
    # profile (adjust_sent, JSON), so a service that ignores it is caught. The part's process profiles from 44 and 45 are now "Advanced".
    """
    ALTER TABLE project_parts ADD COLUMN quality TEXT;
    ALTER TABLE project_parts ADD COLUMN adjust TEXT;
    ALTER TABLE slice_jobs ADD COLUMN quality TEXT;
    ALTER TABLE slice_jobs ADD COLUMN adjust TEXT;
    ALTER TABLE slice_jobs ADD COLUMN adjust_sent TEXT;
    """,
    # 48: a user's id is never given again (users can be deleted since 1.0.12). Without AUTOINCREMENT, SQLite gives
    # a new user the highest id + 1, so the next user after the newest was deleted got their id, and what is
    # stored by id (a personal notification target). Migrations only add, so the table is not rebuilt: the highest
    # id ever given is kept, and a new user who got one at or below it is moved above it at once.
    """
    CREATE TABLE user_id_mark (last INTEGER NOT NULL);
    INSERT INTO user_id_mark (last) SELECT COALESCE(MAX(id), 0) FROM users;
    CREATE TRIGGER users_id_never_reused AFTER INSERT ON users
    BEGIN
        UPDATE users SET id = (SELECT last FROM user_id_mark) + 1
            WHERE id = NEW.id AND NEW.id <= (SELECT last FROM user_id_mark);
        UPDATE user_id_mark SET last = (SELECT MAX(id) FROM users) WHERE (SELECT MAX(id) FROM users) > last;
    END;
    """,
    # 49: a plate the printer stopped during its print (operator 2026-12-09): when the app first saw the printer
    # paused, in attention or in error with the plate's job running, and why (a Msg as JSON). Such a plate that
    # ends without finishing is Rejected by itself, and clearing a stopped printer asks for a confirmation.
    """
    ALTER TABLE project_plates ADD COLUMN stopped_at TEXT;
    ALTER TABLE project_plates ADD COLUMN stop_reason TEXT;
    """,
    # 50: the marker in the job's name on the printer (pf + 8 hex), as its own column with an index (performance
    # review 2026-12-09, M2). The tiles look a printer's job up by it; before, an older job was found with
    # LIKE '%pf…%', which reads every job ever made (31 ms with 300 000 jobs, per tile). Filled for old jobs by
    # the job service at start-up (app/domain/jobs.py), since SQL cannot pick the marker out of the name.
    """
    ALTER TABLE jobs ADD COLUMN name_marker TEXT;
    CREATE INDEX jobs_name_marker ON jobs(name_marker, id);
    """,
    # 51: remote sign-ins on Settings › Remote access (feedback round 2026-12-09, item 22). A sign-in row in the audit
    # log says whether it came from outside (remote), from which network (net, /16 or /48, for the proxy warning)
    # and which forwarding header named another client (via). The triggers keep sums so every period stays quick
    # with years of rows (app/domain/remote_signins.py): per UTC day and user, per user over everything kept (for
    # "All"; the nightly deletion subtracts what it deletes), and per day and network of the successful ones. A
    # user's own sign-ins are read through the partial index on (actor, at).
    """
    ALTER TABLE audit_log ADD COLUMN remote INTEGER;
    ALTER TABLE audit_log ADD COLUMN net TEXT;
    ALTER TABLE audit_log ADD COLUMN via TEXT;
    CREATE INDEX audit_log_remote_at ON audit_log(at) WHERE remote = 1;
    CREATE INDEX audit_log_remote_actor ON audit_log(actor, at) WHERE remote = 1;
    CREATE TABLE remote_signin_days (
        day TEXT NOT NULL,
        user TEXT NOT NULL,
        ok INTEGER NOT NULL DEFAULT 0,
        refused INTEGER NOT NULL DEFAULT 0,
        ok_via INTEGER NOT NULL DEFAULT 0,
        last TEXT NOT NULL,
        PRIMARY KEY (day, user)
    );
    CREATE INDEX remote_signin_days_user ON remote_signin_days(user, day);
    CREATE TABLE remote_signin_users (
        user TEXT PRIMARY KEY,
        ok INTEGER NOT NULL DEFAULT 0,
        refused INTEGER NOT NULL DEFAULT 0,
        ok_via INTEGER NOT NULL DEFAULT 0,
        last TEXT NOT NULL
    );
    CREATE TABLE remote_signin_nets (
        day TEXT NOT NULL,
        net TEXT NOT NULL,
        ok INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, net)
    );
    CREATE TRIGGER audit_log_remote_signin AFTER INSERT ON audit_log
    WHEN NEW.remote = 1 AND NEW.action IN ('login', 'login_failed')
    BEGIN
        INSERT OR IGNORE INTO remote_signin_days (day, user, last) VALUES (substr(NEW.at, 1, 10), COALESCE(NEW.actor, ''), NEW.at);
        UPDATE remote_signin_days SET ok = ok + (NEW.action = 'login'), refused = refused + (NEW.action = 'login_failed'),
                ok_via = ok_via + (NEW.action = 'login' AND NEW.via IS NOT NULL), last = max(last, NEW.at)
            WHERE day = substr(NEW.at, 1, 10) AND user = COALESCE(NEW.actor, '');
        INSERT OR IGNORE INTO remote_signin_users (user, last) VALUES (COALESCE(NEW.actor, ''), NEW.at);
        UPDATE remote_signin_users SET ok = ok + (NEW.action = 'login'), refused = refused + (NEW.action = 'login_failed'),
                ok_via = ok_via + (NEW.action = 'login' AND NEW.via IS NOT NULL), last = max(last, NEW.at)
            WHERE user = COALESCE(NEW.actor, '');
        INSERT OR IGNORE INTO remote_signin_nets (day, net)
            SELECT substr(NEW.at, 1, 10), NEW.net WHERE NEW.action = 'login' AND NEW.net IS NOT NULL;
        UPDATE remote_signin_nets SET ok = ok + 1
            WHERE NEW.action = 'login' AND day = substr(NEW.at, 1, 10) AND net = NEW.net;
    END;
    CREATE TRIGGER audit_log_remote_signin_sorted AFTER UPDATE OF remote ON audit_log
    WHEN OLD.remote IS NULL AND NEW.remote = 1 AND NEW.action IN ('login', 'login_failed')
    BEGIN
        INSERT OR IGNORE INTO remote_signin_days (day, user, last) VALUES (substr(NEW.at, 1, 10), COALESCE(NEW.actor, ''), NEW.at);
        UPDATE remote_signin_days SET ok = ok + (NEW.action = 'login'), refused = refused + (NEW.action = 'login_failed'),
                ok_via = ok_via + (NEW.action = 'login' AND NEW.via IS NOT NULL), last = max(last, NEW.at)
            WHERE day = substr(NEW.at, 1, 10) AND user = COALESCE(NEW.actor, '');
        INSERT OR IGNORE INTO remote_signin_users (user, last) VALUES (COALESCE(NEW.actor, ''), NEW.at);
        UPDATE remote_signin_users SET ok = ok + (NEW.action = 'login'), refused = refused + (NEW.action = 'login_failed'),
                ok_via = ok_via + (NEW.action = 'login' AND NEW.via IS NOT NULL), last = max(last, NEW.at)
            WHERE user = COALESCE(NEW.actor, '');
        INSERT OR IGNORE INTO remote_signin_nets (day, net)
            SELECT substr(NEW.at, 1, 10), NEW.net WHERE NEW.action = 'login' AND NEW.net IS NOT NULL;
        UPDATE remote_signin_nets SET ok = ok + 1
            WHERE NEW.action = 'login' AND day = substr(NEW.at, 1, 10) AND net = NEW.net;
    END;
    """,
    # 52: stock, the 1.0.16 round (docs/features/stock.md). Every item that is not filament keeps kind 'part' and
    # gets a category: 'part', 'consumable', 'tool' or a name an operator made. New fields for the add form (type,
    # supplier, unit, price per piece, order up to); part_no is now the supplier's part number. Locations get an
    # optional area, so shelves can be grouped. stock_options keeps the values an operator added in an open
    # choice field. An import or a count is a batch: its movements carry the batch, and the batch keeps what is
    # needed to undo it (a pending import waits there for "Save").
    """
    ALTER TABLE stock_items ADD COLUMN category TEXT;
    ALTER TABLE stock_items ADD COLUMN type TEXT;
    ALTER TABLE stock_items ADD COLUMN supplier TEXT;
    ALTER TABLE stock_items ADD COLUMN unit TEXT;
    ALTER TABLE stock_items ADD COLUMN price REAL CHECK (price IS NULL OR price >= 0);
    ALTER TABLE stock_items ADD COLUMN order_up_to INTEGER CHECK (order_up_to IS NULL OR order_up_to >= 0);
    UPDATE stock_items SET category = 'part' WHERE kind = 'part';
    ALTER TABLE stock_locations ADD COLUMN area TEXT;
    CREATE TABLE stock_options (
        field TEXT NOT NULL,
        value TEXT NOT NULL COLLATE NOCASE,
        created_at TEXT NOT NULL,
        PRIMARY KEY (field, value)
    );
    CREATE TABLE stock_batches (
        id INTEGER PRIMARY KEY,
        at TEXT NOT NULL,
        user TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('import', 'count')),
        state TEXT NOT NULL CHECK (state IN ('pending', 'done', 'undone')),
        summary TEXT,
        data TEXT
    );
    ALTER TABLE stock_moves ADD COLUMN batch_id INTEGER;
    CREATE INDEX stock_moves_batch ON stock_moves(batch_id) WHERE batch_id IS NOT NULL;
    """,
    # 53: Quality records (docs/features/quality-records.md). A record flag that follows a send to its job, the way
    # timelapse does, and the index of the record folders. Run through _guarded: an installation that ran the
    # contributor's build before this was merged has the tables and columns already, made outside the migrations.
    """
    ALTER TABLE print_requests ADD COLUMN record INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE jobs ADD COLUMN record INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE IF NOT EXISTS quality_records (
        id INTEGER PRIMARY KEY,
        job_id INTEGER UNIQUE REFERENCES jobs(id) ON DELETE SET NULL,
        printer_id TEXT NOT NULL,
        printer_name TEXT NOT NULL,
        model TEXT NOT NULL,
        folder TEXT NOT NULL UNIQUE,
        state TEXT NOT NULL CHECK (state IN ('armed','recording','awaiting_inspection','inspected','abandoned')),
        armed_by TEXT NOT NULL, armed_at TEXT NOT NULL,
        started_at TEXT, ended_at TEXT,
        outcome TEXT,
        verdict TEXT CHECK (verdict IN ('approved','rejected','failed')),
        defects TEXT NOT NULL DEFAULT '[]',
        note TEXT NOT NULL DEFAULT '',
        lot TEXT NOT NULL DEFAULT '',
        plate_type TEXT NOT NULL DEFAULT '',
        verdict_by TEXT, verdict_at TEXT,
        report_version INTEGER NOT NULL DEFAULT 0,
        photo_end TEXT,
        warnings TEXT NOT NULL DEFAULT '[]',
        file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
        file_sha256 TEXT NOT NULL,
        file_name TEXT NOT NULL,
        nozzle REAL, material TEXT NOT NULL DEFAULT '', process_key TEXT NOT NULL,
        sums_sha256 TEXT,
        revoked_by TEXT, revoked_at TEXT, revoke_reason TEXT
    );
    CREATE INDEX IF NOT EXISTS quality_records_file ON quality_records(file_sha256, process_key);
    CREATE INDEX IF NOT EXISTS quality_records_state ON quality_records(state);
    CREATE INDEX IF NOT EXISTS quality_records_printer ON quality_records(printer_id, id);
    CREATE TABLE IF NOT EXISTS quality_record_verdicts (
        id INTEGER PRIMARY KEY,
        record_id INTEGER NOT NULL REFERENCES quality_records(id) ON DELETE CASCADE,
        verdict TEXT NOT NULL, defects TEXT NOT NULL, note TEXT NOT NULL,
        by TEXT NOT NULL, at TEXT NOT NULL, source TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS quality_record_verdicts_record ON quality_record_verdicts(record_id, id);
    -- the record loop looks for flagged jobs that have no record yet; few jobs carry the flag
    CREATE INDEX IF NOT EXISTS jobs_record ON jobs(id) WHERE record = 1;
    """,
    # 54: rows removed from stock together, with one Undo (feedback farm-50, operator 2026-12-20). A migration may not
    # rebuild a table, so the kinds of stock_batches stay 'import' and 'count': a removal is a 'count' (it sets rows
    # to zero) with action 'remove', which the app shows as its own kind. NULL for every batch before it.
    """
    ALTER TABLE stock_batches ADD COLUMN action TEXT;
    """,
    # 55: the objects a print made, from its file (operator 2026-12-21, docs/features/statistics.md). NULL when the
    # file does not say or the print was not sent from the app: such prints are not counted.
    """
    ALTER TABLE prints ADD COLUMN objects INTEGER;
    """,
]


_ADD_COLUMN = re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)\b[^;]*;", re.I | re.M)


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(r[1] == column for r in conn.execute(f"PRAGMA table_info({table})").fetchall())


def _guarded(conn: sqlite3.Connection, script: str) -> str:
    """The migration without an ADD COLUMN for a column the table has already. An installation that ran the
    contributor's build of quality records (53) has its columns, made outside the migrations; the rest of that
    migration is CREATE ... IF NOT EXISTS."""
    def drop(m: "re.Match[str]") -> str:
        return "" if _has_column(conn, m.group(1), m.group(2)) else m.group(0)
    return _ADD_COLUMN.sub(drop, script)


class PerWrite(Generic[T]):
    """A value read from the database, kept until the next write to it (any table, any row).

    For what the status tiles ask for every printer (performance review 2026-12-09): one query answers all of
    them, instead of one query per tile. A full picture is built with no write in between, so 1000 tiles cost one
    read; the live updates read again only after something was written.
    """

    def __init__(self, db: "Database", load: Callable[[], T]) -> None:
        self.db = db
        self.load = load
        self._at: Optional[int] = None
        self._value: Optional[T] = None

    def get(self) -> T:
        now = self.db.changes()
        if self._at != now:
            self._value = self.load()
            # The count from before the load: a write that lands while it reads (from a worker thread on the same
            # connection) makes the next get read again, instead of keeping what was read before it as fresh (code
            # review 2026-12-09, M2).
            self._at = now
        return self._value  # type: ignore[return-value]

    def clear(self) -> None:
        self._at = None


class DatabaseTooNew(RuntimeError):
    """The database is from a newer version of the app (see app/upgrade.py)."""


class Database:
    def __init__(self, path: Union[str, Path]) -> None:
        self.path = str(path)
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            if str(path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._migrate()
        # A second connection, only for reading, for the pages that read much (the log, the statistics). With
        # WAL a reader does not stop the writer, so such a page no longer holds up the status wall and the
        # printers' updates while it is built (measured 2026-12-07: other pages waited up to 6 s). A database
        # in memory has one connection only.
        self._read: Optional[sqlite3.Connection] = None
        self._read_lock = threading.Lock()
        if str(path) != ":memory:":
            self._read = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
            self._read.row_factory = sqlite3.Row

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        # A database made now belongs to a new installation (app/features.py: new defaults only for those)
        self.created = version == 0
        if version > len(SCHEMA):
            # Block against downgrades (step 6): an older version must never write to a newer database.
            raise DatabaseTooNew(f"database schema {version} is newer than this version ({len(SCHEMA)})")
        for i, script in enumerate(SCHEMA[version:], start=version + 1):
            try:
                script = _guarded(self._conn, script)
                self._conn.executescript("BEGIN;" + script + f"PRAGMA user_version = {i}; COMMIT;")
            except sqlite3.Error:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")  # each migration is all or nothing
                raise

    def changes(self) -> int:
        """How many rows have been written through this connection since it opened. Every write goes through it,
        so a value read from the database is still true while this number stays the same (``PerWrite``)."""
        return self._conn.total_changes

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, tuple(params))

    def executemany(self, sql: str, rows: Iterable[Iterable[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, (tuple(r) for r in rows))

    @contextmanager
    def transaction(self, immediate: bool = False):
        """All or nothing, and one write to disk (for example an import of thousands of rows). `immediate` takes
        the write lock at once, so a check made inside holds until the commit, also against another process."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield self
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def one(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchone()

    def all(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def read_all(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        """As ``all``, on the connection for reading: for large reads away from the event loop. It sees
        everything written before the call."""
        if self._read is None:
            return self.all(sql, params)
        with self._read_lock:
            return self._read.execute(sql, tuple(params)).fetchall()

    def read_one(self, sql: str, params: Iterable[Any] = ()) -> Optional[sqlite3.Row]:
        if self._read is None:
            return self.one(sql, params)
        with self._read_lock:
            return self._read.execute(sql, tuple(params)).fetchone()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
        if self._read is not None:
            with self._read_lock:
                self._read.close()
