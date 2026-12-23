# Direction for the app (review 2026-11-29)

Written at the operator's request on 2026-11-28: go through the improvements, the feedback and other relevant sources, and form a picture of what the app is to become, how it is to look, and how development can get better. The document is to steer further development. It is updated when the operator changes direction.

**Sources:**
- the requirements ([requirements.md](requirements.md)) and the working rules of the development sessions
- the roadmap (docs/roadmap.md)
- 27 design documents in docs/design (12 are left after later clean-ups)
- 135 commits from 2026-11-22 to 2026-11-28
- the operator's decisions in the sessions, and the notes on how the operator wants to work
- the references Bambuddy and Prusa Connect Local

## 1. What the app is

**A local control centre for a farm of Bambu Lab and Prusa printers.** It gives an overview of all the printers at a glance, and a fast and safe way from file to print. Everything runs on the farm's own network, without a cloud and without WAN.

- **Size:** 62 printers today, in 7 racks plus the Prusa rack. The goal is 100 and later several hundred (the roadmap: "700 printers"). Everything must cope with many tiles, many simultaneous starts and many screens.
- **Who uses it:**
  - operators on the floor, who are often not logged in (the device is the identity), write in English and may read Ukrainian
  - the TV wall, which is on around the clock
  - the administrator (the operator), who sets it up and decides the direction
- **What it replaces:** Bambuddy and Prusa Connect Local in daily operation. They are references for function and look. The operator points there when something feels cumbersome (#20, the print dialog and the archive).

### The core tasks, in order

1. **See the farm.** The status wall and the tiles: what is printing, what is finished, what has an error, and when something becomes free. It must always be readable, also on a TV from a distance.
2. **Get a file out to the printers.** From the archive: choose a file or versions, choose printers or "any", and press Print. The warning comes only when something actually suggests that the printer is not ready.
3. **Know what needs me.** Attention and messages at the bottom right. Only what requires a person.
4. **Know what the app is doing.** The messages about the background, and "Next: …" with the reason.
5. **Keep the files in order.** An archive with folders, versions and filters.

The rest of the app supports these five: control, maintenance, firmware, slicing, camera, notifications, statistics and the floor plan.

## 2. What the operator has shown they want (patterns)

### a) Less friction, not more safeguards
The clearest pattern. Safeguards that required clicks were removed as soon as they met reality:

| Built | What happened | Now |
|---|---|---|
| "Plate cleared" and "Plate checked", waiting time after finishing | #14, #15, #16: "have to force the start every time", "not ideal" | Removed. A warning when sending only when the printer reports something (K1) |
| Queue with copies and group queues | #16, #18: unclear what is waiting, an old file was sent | Removed. The queue is only a safety net (K3, K4) |
| Safety alarm from temperature | #19: "crying wolf", 6 false alarms in 4 days | Removed. New plan in the roadmap |
| Plate confirmation as a checkbox | The operator: "not a fixed confirmation, but a warning" | A warning with "Send anyway" |

**Principle:** trust the operator, and speak up only when there is a real signal. Every safeguard must have a clear signal and a low price in clicks, otherwise it is not to be built. The printer's own state (busy, disconnected) is the only thing that stops hard.

### b) Calm and readability
#3, #4, #5, #8 and #9: "looks ugly", "all the boxes end up different sizes", "make everything readable all the time", "use a small ‹!› instead of error text".

**Principle:**
- Fixed tiles of equal size.
- Short text, and details behind an icon, the pointer or the panel.
- Never text that says nothing. Examples: "no job", empty fields, internal terms.
- 24-hour clock.
- The dark and the light theme must both look good.
- The reference for the look is Bambuddy: dark surfaces, clear tiles, green for action and selected, small badges (file type, status).

### c) Do it where you are
#20: "most of this should be on the previous screen". #11: files as a list with a thumbnail and filters.

**Principle:** the action is where the decision is made. Dialogs over the page, not new pages. Selected files and printers come along.

### d) Explain why
#18: "why does it say Next here?". #17: the wrong text for the error code.

**Principle:** when the app does something or refrains from it, the user must see why (the reason on the tile, messages about the background). Data from the printer must be correct (text per model), and what is unknown is shown as unknown ([requirements.md](requirements.md)).

### e) Scale drives the choices
The operator thinks in racks and many printers: selecting many (5b), "any", batches in the start rules, and the floor plan (#2).

**Principle:** every feature is assessed for 60 and for 500 printers. Lists, filters and actions on several printers must work with many.

### f) How the operator wants to work with me
- Rather ask once too often, with the choices collected.
- Summarise and propose before coding when it comes to feedback.
- Short sessions and answers, and few screenshots.
- Build and simulate first, and collect the physical tests.
- Install as we usually do: commit, VM via the update helper, and check afterwards.
- Decides quickly and clearly, and expects me to follow the decision all the way. One example is the safety alarm, which was deleted completely.

## 3. How it is to look

- **The status wall:** equal tiles in a grid per rack, with S, M, L and XL and full screen. The tile shows name, model, state, progress, time and the file image. Errors are shown as "!" with text on hover and in the panel. An idle printer has "Print".
- **The panel for a printer:** state and job, "Next: …" with the reason, control, camera and files on the printer.
- **The archive:** status line, folder tree, large tiles or a list with thumbnails, filters, a selection bar (Print with options, Group as versions, Move, Delete).
- **The print dialog:** file or options, "Specific printers" as tiles or "Any [model]", material, and the warning in the dialog.
- **Attention:** only what needs a person, grouped by reason.
- **Messages at the bottom right:** what the app is doing. "Needs you" stays longer and links to Attention.
- **Language:** English and Ukrainian (Norwegian was dropped 2026-12-18). The texts are in one place and can be corrected in the app.

## 6. Recommendations for development

### What went wrong on 2026-11-27 and 2026-11-28, and what it teaches us

| Event | Type | Lesson |
|---|---|---|
| A start hung for over an hour ("start confirmed") and blocked the printer and the update (1-09) | State without a time limit | Every waiting state must have a time limit and a test |
| The clean-up at the upgrade (K6) missed 10 sends on 3A | Migration tested only on synthetic data | Try migrations on a copy of the production database before installing |
| The screenshot tool could not handle the CSS colours, and drew the dialog under the page | Third-party library | Look at the result (one screenshot), not just that the code runs |
| 24,381 of 24,789 requests last night were `/api/activity` | A query every 3 seconds from screens that are always on | Measure the load. Use the existing stream (`/events`) or pause when the tab is hidden |
| The print dialog had to be redone after screenshots from the operator | UI built before the operator saw it | Show a sketch or a screenshot before larger screens are built |

### Specific steps

**To avoid unexpected errors**
1. **Trial installation before every installation.** Fetch a copy of the VM's database (the backup already exists). Start the new version locally against the copy in simulator mode, without printers. Check that the migration and the clean-up give what we expect, and that the pages work. Can become one script: `scripts/trial_install.py`.
2. **Review of the states.** Every state in job, send, hold and start must have a way out: a time limit, reconciliation or a button with an explanation. Write a test that goes through the table of states and fails if one lacks a way out.
3. **Smoke test after installation** (2 minutes), the same recipe every time:
   - the pages and health
   - an upload through the port
   - an active start does not block

   Can become one script.
5. **Physical verification earlier, in small pieces.** "Tests at the end" has given speed, but the gap is now large. Proposal: after each installation the operator runs the 2–3 beta tests that concern what is new, on one test printer. Claude starts prints only on test printers after the go-ahead.

**Status 2026-11-29: items 1 and 3 are built.**
- **Trial installation:** `.venv/bin/python scripts/trial_install.py --ssh USER@HOST --key …` fetches a copy of the database, disables the printers in the copy, and starts the code in the working tree against it on port 8030. It reports changes in the database (schema, tables, sends cancelled by the system, new settings), whether the pages answer, and errors in the log. The report is in `data/trial-install/report.md` (outside Git). Against the sample database for schema 27 it showed the migration to 28 and that the clean-up cancelled one waiting send.
- **Smoke test:** `.venv/bin/python scripts/smoke_test.py --ssh USER@HOST --key … --expect <version>` checks health, version, 13 pages and API calls, that an upload reaches the app, starts that hang (> 10 min), sends that have waited over an hour. A 502 in a short window counts as a restart. It would have caught both the 411 on upload and the start that hung on 1-09.

**To develop more efficiently**
6. **One command for the whole check** before a commit: tests, design, language, JavaScript check and building the image. Lint (ruff) and Node are not on the Mac without the network. They can be put in the build cache once, so the check works offline.
7. **A sketch before building** new screens: a simple HTML sketch in the app's style or a screenshot from the reference, approved by the operator. It saves rework as with the print dialog.
8. **One living document** (this one) that says what the app is. The design documents are kept as history, with a status at the top: current, replaced or removed. Then we do not have to read 6,500 lines to know what applies.
9. **Fixed sessions:**
   - fetch feedback
   - summarise
   - decide, with the questions collected
   - build
   - full check
   - trial installation (`scripts/trial_install.py`)
   - install
   - smoke test (`scripts/smoke_test.py`)

   A short report at the end, with simulated and physically verified on separate lines.
10. **Less at a time out to the VM.** One installation per topic, with the changelog written before the build (we already do this). Then it is easier to see what caused a problem.

### For everyone, and adaptable (operator 2026-12-07)

The app and the installer must be usable by people with little technical knowledge, and adaptable enough for professionals. This counts as much for the guides as for the app.

- **The defaults carry a new user the whole way.** Installing, adding a printer and printing a file need no setting changed and no document read beyond the guide on the stick and the [user guide](../app/web/help/user-guide.md).
- **Everything that can be adapted is written down in one place:** [operations/configuration.md](operations/configuration.md) for what is set outside the app, the Settings pages for the rest.
- **The texts stay in step with the app.** The routine is [release-checklist.md](release-checklist.md), and tests fail when a guide names a page, a button or a setting that is not there.

### Branches and releases (operator 2026-12-06)

Two branches from 2026-12-06. Before that, everything was committed on `main`.

- **`main` is what is in operation.** Every commit on `main` is, or can be, installed on the VM. Nothing is committed directly to `main`; it gets changes only by merging `dev` or a hotfix.
- **`dev` is the working branch.** Daily work is done on a short branch from `dev`, one per item (for example `claude/<item>`), that is merged into `dev` on its own when it has passed review (operator 2026-12-10). The tests pass before a merge.
- **Release:** when `dev` is ready, merge it into `main` without fast-forward (`git merge --no-ff dev`), so the history shows what went out, and tag the merge commit `v<version>` (for example `v1.0.26`). Only `main` is built and installed on the VM: trial installation, build, update helper, smoke test, as before. A new version number (`app/__init__.py`) and its section in `CHANGELOG.md` are made on `dev` before the merge.
- **Hotfix:** branch from `main` (`hotfix/…`), merge into `main` with a new tag, then merge `main` back into `dev`.
- **Versions:** a build from `main`, or from a release tag, is a release build (`1.0.26.25+g…`). A build from any other branch is marked `~dev` before the number (`1.0.27~dev.245+g…`, image tag `1.0.27-dev.245-g…`). It sorts before every release build of the same version, so the self-update refuses it as older, and it is never installed on the VM. `PRINTFARM_CHANNEL=release|dev` overrides the branch (`packaging/deb/build.py`, `dev_build`).
- **The changelog in fragments** (operator 2026-12-11). Each branch writes its changelog lines in `changelog.d/<branch>.md`, with its own Simulated and Physically verified note, and leaves `CHANGELOG.md` alone; the release folds them into the version's section (`scripts/changelog.py fold`). Before, every branch edited the same section and nearly every merge conflicted on the Simulated line.
- **The gate** before a merge to `main` is the local check. GitHub Actions also runs the tests on every push to `main` and `dev` and on pull requests (`.github/workflows/tests.yml`), but the local check is the gate. One command since 2026-12-07: `.venv/bin/python scripts/release_check.py` (the whole test suite, the changelog, documents against the code, and no private names in tracked files), then the list for a person in [release-checklist.md](release-checklist.md), with the trial installation when the database or the start-up changed.
- **On GitHub (the operator):** protect `main` against force-push and deletion. The published repository gets a snapshot of `main` at each release; a pull request from outside goes against `main` and is taken in by hand, as [CONTRIBUTING.md](../CONTRIBUTING.md) says.

Claude commits on `dev`, and merges to `main`, tags and pushes only when the operator asks.
