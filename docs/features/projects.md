# Projects: orders with parts, counts and clearing the plate

An administrator switches Projects on under Settings › Features ([tiles-and-control.md](tiles-and-control.md)). It is
off by default. Phase 1 built 2026-12-08, simulated; not yet used on real printers. The design, decided with the
operator, and the phases still to come are in [design/projects.md](../design/projects.md).

## What a project is

- A **project** is one order: a name, a reference (an order number), a note and a priority, **High**, **Medium** or
  **Low**. It is made as a **Draft**, works once **Activated**, and can be **Paused**, **Resumed**, **Cancelled** and
  **Copied** (a new draft with the same parts, files and, when the original no longer holds them, printers).
- A project has **parts**, each with a **target count** (good parts wanted), from 1 to 1 000 000. A part can be paused
  on its own; the target can be changed while the project runs.
- Each part has **one approved file per printer type**. A printer type is a model and a nozzle ("Bambu Lab P1S
  0.6 mm"), read from the sliced file. A source file is sliced by the app (below).
- Each file has **parts per plate**, filled in by hand; a file cannot be approved until it is filled in. A new file
  for the same type replaces one that is not approved yet; an approved one keeps working until the new one is
  approved. After the first Accepted plate the file is **locked**: it can no longer be changed or removed, only
  replaced by a new version, and what the old version made still counts.
- The project is **Done** by itself when every part has its target count and nothing is in progress. A correction
  that leaves a part short makes it active again.

## Source files and automatic slicing (phase 2)

Built 2026-12-08, simulated. Decided with the operator before the build:

- Each part has one **drop zone** (operator 2026-12-08: one place, not two boxes). Drag one or more files onto it,
  or press **Choose files**; they are sent at once and sorted by kind:
  - a **source file** (STL, 3MF, OBJ, STEP) is sliced for every printer type among the project's own printers
    (reserved, and the pool), not the whole farm, with the **material** chosen beside the zone. A 3MF project from
    OrcaSlicer or Bambu Studio keeps **its own settings** (layer height, walls, infill, supports) when it was made
    for the same printer brand; for another brand the printer's own profile is used, and the table shows the
    differences. A type that already has an uploaded sliced file keeps it.
  - **finished G-code** (`.gcode.3mf`, `.bgcode`, `.gcode`) is used as it is, only on the type it was sliced for.
  Without the slicing service the zone says that source files cannot be used, and takes G-code only.
  When none of the project's printers reports its nozzle yet (switched off, or no contact), there is no type to
  slice for: the drop and the part say so, and **Slice for new types** slices once a printer does.
- **Printer types** shows each type with its printers and one state: **Slicing**, **Awaiting approval**,
  **Approved**, **Failed** (with the reason, and **Upload sliced file** on the source file's page), **Not sliced** or
  **No source file**. **Slice for new types (n)** slices for types that came after; **Slice again** makes a new
  version of one type, which is approved before use while the approved one keeps working.
- **Files and approval** shows every file of the part: type, where it came from, process profile, layer height,
  walls and infill, supports, print time, grams and parts per plate. A value that differs from the others is
  flagged (layer height, walls and infill, supports, parts per plate). Each file is approved on its own;
  **Approve all alike** approves the files that await approval, have parts per plate and differ in nothing.
- **Parts per plate** is filled in from the number of objects on the plate when the file tells it (Bambu, Prusa
  files with `objects_info`, and `.gcode` from OrcaSlicer by its object table), and shown as "n objects in the
  file". It is confirmed by approving.
- Slicing uses the slicing service and its defaults (Settings › Slicing). Without it, the source box says so and
  sliced files work as in phase 1.

### Slicer settings (a part's own process profile)

Built 2026-12-08, covered by tests (the simulator has no slicer). Decided with the operator: one profile per part,
its settings carried over to each printer type, in a section that is folded away.

- Each part has **Slicer settings**, closed by default; its summary line shows the chosen profile, or "Default
  profiles (Settings › Slicing)". Nothing chosen = slicing as before.
- The list offers every process profile the slicing service has for the project's printer types (system profiles
  and profiles uploaded under Settings › Slicing), grouped by type.
- On a printer type the chosen profile fits, it is used as it is. On the other types the type's own default
  profile is used, with these settings carried over from the chosen one: layer height (kept within what the
  nozzle allows), walls, top and bottom shells, infill density and pattern, supports, brim, seam and ironing.
  Speeds, accelerations and line widths stay the type's own. The section lists what each type gets, and the
  approval table shows "settings from <profile>" on such a file.
- **Own profile per printer type** (a tick, off by default): one list per type, where a type can get another
  profile than the part's. Empty = the part's profile, carried over. Taking the tick off removes them.
- A chosen profile also wins over the settings in a 3MF source file; the model is then placed and turned again.
- Changing a profile slices the part again for every type whose profile changed. The new files await approval; an approved or
  locked file keeps working until its new version is approved. A type with an uploaded sliced file keeps it. A
  slicing asked for before the latest change is not used.
- The choice needs the slicing service from 1.0.11: an older one would ignore it, so the slice job fails with
  "The slicing service is too old…" instead of making a file with the default settings.

## Where the files live

In the file archive, under a top folder **projects**: one folder per project, named by its reference (by its name
when it has no reference), and one folder per part inside it: `projects/<reference>/<part>`. Files keep the name they
were uploaded with. A file that is already in the archive moves into the part's folder when it is added, since the
archive keeps one copy of a file. A new reference or name renames the folder. A copied project gets its own folder; its
parts point to the same files until new ones are uploaded. **Copy project** has three ticks, all on by default:
**Source files**, **Materials** and **Slicer settings** (the part's profile and its profiles per type). Nothing is
sliced in the copy until it is asked for. The copy is a new order: its name gets " (2)" when taken, it has no
reference until you give it one, and it opens on Parts and files. A folder name that is taken also gets " (2)". The archive does not lock
the files: a file moved out of the folder still works; a file in the trash is no longer pulled.

## Printers: reserved and the pool

- A row, a rack or a printer can be **reserved** for one project (the project page), or put in the **pool** (the
  Projects page). A printer is reserved for at most one draft, active or paused project at a time.
- A printer reserved for an active project works only for that project. Otherwise, a pool printer works for every
  active project, in order: priority, a started project before one that has not started, the oldest first.
- Activating a project while a project of lower priority has started asks: **Jump ahead**, or **Let … finish first**
  (stored, so the waiting project comes after it until that one is no longer active).
- Ordinary sends to "any printer" or a rack pass reserved printers by. A send to a reserved printer by name warns
  first ("Reserved for the project …") in the print dialog, and goes when the operator sends anyway.
- A project with no reserved printers while the pool is empty has no printer at all: its Printers tab says so and
  links to the pool. Each tab keeps its place: an action, or an error, comes back to the tab it was sent from.

## Pull, not push

The project is a backlog. Nothing is sent to a printer until the operator has cleared its plate:

- **Clearing the plate** sets the printer's **ready flag** in the database. After 10 seconds (the undo window) and
  2 more (an Undo sent in the last second still counts) the queue's round gives the printer **one ordinary send** for the part furthest behind: the largest share of its target
  left, then the older part. Among that part's approved files for the printer's type, only those that pass the same
  file and material check as any send are taken, and the one with the most parts per hour wins.
- From there on it is the queue as it is ([queue-and-start.md](queue-and-start.md)): the start rules, holds, the time
  limit on a waiting send. A send that expires is pulled again in a later round.
- A printer with an ordinary send waiting for it pulls nothing; the ordinary send is served first.
- The ready flag goes when the printer starts printing anything, also from outside the app. So a printer pulls one
  plate per clear, and a restart of the app keeps the ready printers. The flag keeps the name of the ended job the
  printer showed at the clear: when the app later sees another ended job, the printer printed while the app did not
  see it (the app was down, or had no contact), and the flag goes, so nothing is pulled onto a full plate. A printer
  that does not report the job name is caught only when it showed no ended job at the clear.
- When a ready printer cannot pull, the tile says why: no approved file for its type, no file fits the loaded
  filament, every part has its count, or the printer's own reason. Attention lists types with no approved file and
  ready printers that cannot start; a line about a part links to the part, one about plates without a verdict to
  the plate log. The Attention heading counts printers, as the badge in the menu does; each list has its own count.

## Clearing the plate

- A finished plate shows **Clear the plate: part × n** on the tile, with two buttons: **Accepted** and **Rejected**.
  One tap gives the verdict, releases the printer (as Release does) and sets the ready flag. No question is asked;
  the message has **Undo** for 10 seconds. Undo puts back everything the clear changed, also the printer's holds
  and failed transfers that the release cleared. Once a plate has been sent to the printer, Undo is too late.
- A print that failed or was cancelled is **Rejected** by itself. The tile shows one button, **Cleared**; whichever
  button is used, it stays Rejected.
- A printer that has no plate to judge (new, or back from other work) gets **Ready for projects**.
- Several at once: on the Status page, **Select** shows **Accepted (n)** and **Rejected (n)** for the selected printers
  that wait to be cleared (`POST /api/printers/bulk`, actions `accept` and `reject`). Attention has **Waiting to be
  cleared**, oldest first, with buttons on each line and boxes to tick several. One Undo takes back all of them.
- A printer that starts printing something else before its plate was cleared has the plate cleared by the system,
  without a verdict; the verdict can still be set on the job page.
- **Correction:** the job page of a plate shows its verdict, with **Change to Accepted** or **Change to Rejected**.
  Who and when is kept.
- **Three Rejected in a row** for one part on one printer stop that printer from pulling the part. **Try again** on
  the tile or the project page lets it try again.

## Started again on the printer

When an operator starts a print on the printer's own screen without clearing the plate in the app (decided with
the operator 2026-12-08):

- The app sees this as a new job on the printer, or the printer printing (or preparing) under another job name.
  A printer that is only busy after a finish (a CORE One unloading filament or moving an axis) has not started
  again, and its plate waits for a tap.
- **The plate that was on the printer** is cleared by the system with the verdict its end gives: a print that
  finished is **Accepted**, marked "assumed"; a failed or cancelled one stays **Rejected**; a print whose end the
  app did not see gets no verdict, and Attention lists the project's plates without one. Each can be changed on the
  job page.
- **The new print** becomes a plate of its own when it is a project file: the name on the printer carries the file's
  marker, so the file is known for sure. It gets a job, counts as in progress at once, and gets **Accepted** and
  **Rejected** when it ends. This works only on printers that report the name of the print (Bambu Lab). A CORE One
  does not, so its print is not counted; it is left for a later round.

## With the door as the ready signal

Where the door is the ready signal ([door-ready.md](door-ready.md)), the door and the tap release the printer the
same way: the release is marked on the printer's last start. A tap after the door marks it again with the
operator's name; Undo on the tap puts back what was there before, so the door's release stays. The door does not count a plate or set the ready
flag: the plate still waits for **Accepted** or **Rejected**, and those buttons take the tile's place before the
door's Undo. Counting a door cycle as Accepted is left for later.

## Counting

The count is read from the plates, never kept as a counter:

- **Done** is the parts of every Accepted plate, plus adjustments by hand.
- **In progress** is the parts of plates on their way, printing or waiting for a verdict, and of project sends that
  have no job yet. They count against the target, so a part is never pulled past it by more than one plate.
- **Adjust** on a part changes the done count by a number, with a reason; who and when is shown on the project page.

## The project page

The project page opens on **Overview**; **Parts and files**, **Printers** and **Plates** are the other tabs. The
overview (sketch approved by the operator 2026-12-08) is read from the plates and jobs already stored:

- **Done** of the target, with in progress and left; **Pace**, good parts in the last 24 hours and the 24 before;
  **Rejected**, the share of plates with a verdict, and how many failed by themselves. **Finished** shows the
  forecast (below), or the date for a done project.
- **Needs a person**: plates waiting to be cleared, ready printers that cannot start and why, parts without an
  approved file for a printer type, and plates without a verdict, each with a link.
- **Good parts per day**: Accepted and Rejected parts per day, from the first day with a verdict (at most 7 days).
- **Parts**: progress and the share Rejected; the worst part is marked.
- **Printers now**: of the printers working for the project, how many are printing, waiting to be cleared, ready but
  unable to start, or off or in maintenance.
- **Most rejected, per printer**, with blocks, and how many printers have no Rejected plate.
- **Material and time so far**: filament, filament on Rejected plates, printer hours, and per good part, from the
  sliced files' estimates (not weighed).

## Forecast and the TV wall (phase 3)

Built 2026-12-08, simulated.

- **Finished** on the overview and in the Projects list gives two times for an active or paused project:
  - **Earliest:** every printer working for the project prints each part's fastest approved file for its type, one
    plate after another, with no waiting; the parts follow one another. "Cannot be said" when a part has no approved
    file with a print time for any of the printers, or when no printer works for the project; the overview, the
    list and the band say which.
  - **At today's pace:** what is left of the targets at the pace of Accepted parts in the last 24 hours. Without an
    Accepted plate in that time, there is no pace.
- **The TV wall** (Status › Wall view, except the map) shows a band over the racks with each active project:
  name, reference, a bar, done of target and the two finish times; a project done in the last 12 hours stays in the
  band as "Done 14:20". The band is read every 30 seconds. The finished notice is also in the app's messages; nothing
  is sent out of the app.
- **The plate log** on the **Plates** tab can be filtered by part, printer and verdict (Accepted, Rejected, No
  verdict, Not cleared); **Download CSV** gives the plates the filter shows, all of them.

## Traceability

Each plate keeps its job, part, printer, file name and checksum, parts per plate, when it was sent, started and
ended, the verdict and who gave it, who cleared it and who corrected it. The project page lists the latest plates,
and **Download CSV** gives all of them. Every change to a project is in the log.

## Roles

Operators and administrators create and manage projects and clear plates. Viewers see the projects and their
progress.

## Limitations

- **The ready flag after a print the app did not see.** The flag remembers the print that had ended when the plate
  was cleared, and is dropped when the printer shows another ended print. If the printer prints the **same file**
  again while the app is down or has no connection, or if the printer does not report the name of the print, the
  app cannot tell the two prints apart: the flag stays, and the printer may pull a plate onto a full build plate.
  Clear the plate in the app before starting anything on the printer's own screen, and look at the printer after
  the app has been down. Accepted by the operator as a known limit (2026-12-08).

## Not in phase 1

Nothing is left of the three phases in the design: [design/projects.md](../design/projects.md), "Build plan".
