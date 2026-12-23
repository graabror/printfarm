# Projects: orders with parts, counts and clearing the plate

An administrator switches Projects on under Settings › Features ([user guide](../../app/web/help/user-guide.md#features-you-can-switch-off)). It is
off by default. All three phases of the design were built from 2026-12-08, simulated; not yet used on real printers.
The design, decided with the operator, is in [design/projects.md](../design/projects.md).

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
  or press **Choose files**; they are sent at once and sorted by kind. **Choose from the archive…** beside it
  (feedback #36, operator 2026-12-10) opens a search among the files already in the archive, in every folder;
  **Use** sorts the chosen file the same way. A file at the top of the archive moves in under the part's folder,
  as an upload of the same file does (the archive keeps one copy); a file in a folder, such as another project's
  part or a folder sorted by hand, stays where it is and the part uses it there (Kvalitet L3, 2026-12-10; until
  then it moved, out of the other project's folder). The search is done by the database: the files with a
  matching extension and name, newest first, at most 50. A file already on the part, or a source file while automatic slicing
  is off, is listed with the reason and cannot be chosen (`GET /api/projects/<id>/archive?part=&q=`, operator):
  - a **source file** (STL, 3MF, OBJ, STEP) is sliced for every printer type among the project's own printers
    (its own printers and the shared printers), not the whole farm, with the **material** chosen beside the zone. A 3MF project from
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
  walls and infill, supports, print time, grams and parts per plate. On a file that awaits approval, a value
  that differs from the other printer types (layer height, walls and infill, supports, parts per plate) is
  marked in its cell with the others' value beside it ("the others: 2 · 15 %"); a difference is a warning, not an
  error, and is approved if it is intended. An approved file is not marked. Save and Approve come back to the
  same row. Each file is approved on its own;
  **Approve all alike** approves the files that await approval, have parts per plate and differ in nothing.
- **Parts per plate** is filled in from the number of objects on the plate when the file tells it (Bambu, Prusa
  files with `objects_info`, and `.gcode` from OrcaSlicer by its object table), and shown as "n objects in the
  file". It is confirmed by approving.
- Slicing uses the slicing service and its defaults (Settings › Slicing). Without it, the source box says so and
  sliced files work as in phase 1.

### Slicer settings (print quality)

Built 2026-12-08 as a profile list; replaced on 2026-12-08 (1.0.12) by **Print quality**, after the operator called
the list of about 180 profile names chaos. Covered by tests and a trial against the real slicer (the simulator has no
slicer). How the choice is made per printer type: [slicing.md](slicing.md), "Print quality".

- Each part has a section **Print quality**, closed until something is chosen; its summary line says the choice
  ("Print quality: Strong · 1 changed"), or "Default" when nothing is chosen.
- Four buttons: **Standard**, **Fine detail**, **Strong** and **Fast**. Under them, one line per printer type of the
  project says what the choice gives there ("CORE One 0.4: 0.20mm STRUCTURAL @CORE One 0.4 + at least 4 walls · at
  least 25 % infill"). Nothing chosen = each type's default from Settings › Slicing.
- **Adjust** (folded): layer height, walls, infill, supports and brim, put on top of the chosen quality for every
  type alike. Empty = from the profile.
- **Advanced** (folded): an exact profile per printer type. The list holds only the profiles made for that model
  and nozzle; **Show all profiles** shows the rest. An exact profile wins over Print quality for its type; Adjust
  still applies. On a type the profile does not fit, its settings are carried over to the type's own profile
  (layer height kept within the nozzle, walls, shells, infill, supports, brim, seam and ironing; speeds stay the
  type's own).
- A part that had a profile from before keeps it: it is shown under Advanced for each type, and saving the form
  keeps it there.
- A chosen quality, Adjust or an exact profile also wins over the settings in a 3MF source file; the model is then
  placed and turned again.
- Changing any of them slices the part again for every type whose result changes. The new files await approval;
  an approved or locked file keeps working until its new version is approved. A type with an uploaded sliced file
  keeps it. A slicing asked for before the latest change is not used.
- The approval table shows the quality and the profile it became ("Strong → 0.20mm STRUCTURAL @CORE One 0.4"), and
  what the app added on top, under it.
- It needs the slicing service from 1.0.12 when something is added on top of the profile (Strong, Fast with thicker
  layers, Adjust), and from 1.0.11 for an exact profile carried over: an older one would ignore it, so the slice job
  fails with "The slicing service is too old…" instead of making a file with other settings.

## Where the files live

In the file archive, under a top folder the app shows as **Projects** (Проєкти in Ukrainian; on disk and in a backup it
is `projects`, and it cannot be renamed; decided 2026-12-09, 1.0.16): one folder per project, named by its reference (by its name
when it has no reference), and one folder per part inside it: `projects/<reference>/<part>`. Files keep the name they
were uploaded with. A file that is already in the archive moves into the part's folder when it is added, since the
archive keeps one copy of a file; one chosen with **Choose from the archive…** from a folder stays in that folder. A new reference or name renames the folder. A copied project gets its own folder; its
parts point to the same files until new ones are uploaded. **Copy project** has three ticks, all on by default:
**Source files**, **Materials** and **Slicer settings** (the part's print quality, Adjust and its profiles per type). Nothing is
sliced in the copy until it is asked for. The copy is a new order: its name gets " (2)" when taken, it has no
reference until you give it one, and it opens on Parts and files. A folder name that is taken also gets " (2)". A file moved out
of the folder still works. A file that a draft, active or paused project uses, to print or as a part's source, cannot be moved to the trash (feedback
#45), unless Projects is switched off; a file that was in the trash from before is not pulled.

## Printers: own printers and shared printers

The words were "reserved" and "pool" until 1.0.16 (operator 2026-12-09).

- A row, a rack or a printer can be one project's **own printers**, or be one of the **shared printers**. A printer is
  an own printer of at most one draft, active or paused project at a time.
- **Choose printers…** on the project's Printers tab (and **Choose printers…** under Shared printers on the Projects page) opens
  one dialog for both (sketch approved by the operator 2026-12-08, added 1.0.12):
  - Left, a tree **Row → Rack → Printer** with boxes; a partly chosen row or rack shows a dash, and one click on it
    chooses all of it. Without rows (Settings › Racks) the tree starts at the racks; printers in no rack are under
    "Not in a rack". Each printer shows model, nozzle and contact, "Own printer of <project>" when another project
    holds it (it cannot be ticked then), and "Shared". A printer whose type has no approved file in any of the
    project's parts is grey with "No approved file for <type>", but can still be ticked, since a source file is
    sliced for the types the project's printers have. A project without approved files greys nothing.
  - Filters: search (name, rack, model), model, nozzle, **Only with a file for this project** and **Only free**.
  - Right, **Chosen (n)**, grouped as rows, racks and printers, each with **Remove**.
  - **Own printers of <project>** / **Shared printers (all projects)** switches what is being chosen; **Save** saves what changed
    in either in one go: both are saved, or, on an error, neither. **Cancel** or Esc leaves everything as it was.
  - Saved as rows, racks and printers, as chosen: a whole rack is kept as the rack, so printers added to it later
    come along, and a row only when the row itself was ticked (whole racks that happen to fill a row stay racks).
    The rest are saved one by one. An entry that covers no printer at the moment (an empty rack or row, an archived
    printer) stays, listed under Chosen with 0 printers, until it is removed there. A choice that includes a
    printer that is another project's own printer is refused as a whole.
  - **Choose on Status** opens the Status page in Select mode with the choice ticked, and without the bar's actions
    (pause, maintenance, Accepted …), so nothing happens to the printers while choosing. **Use for <project>** (or
    **Use as shared printers**) in the selection bar brings the ticked printers back to the dialog, still unsaved; **Done**
    leaves it and returns to the ordinary Select mode.
  - Keyboard: the tree is one tab stop; arrow keys move, → opens, ← closes or goes to the parent, Space ticks. A
    screen reader hears it as a tree with checked, partly checked and disabled items. On a phone the dialog fills
    the screen, the tree above the chosen list.
- The Printers tab lists the own rows and racks one per line with **Remove**, and the printers chosen one by
  one on a single line. The Projects page shows the shared printers as one line, folded under **Shared printers**,
  with **Printing now**: each shared printer that prints for a project, which project and part, the percent and the
  finish time, the ones waiting to be cleared, and how many print something else, are idle or have no contact. Without JavaScript the earlier select is
  shown instead.
- An own printer of an active project works only for that project. Otherwise, a shared printer works for every
  active project, in order: priority, a started project before one that has not started, the oldest first.
- Activating a project while a project of lower priority has started asks: **Jump ahead**, or **Let … finish first**
  (stored, so the waiting project comes after it until that one is no longer active).
- Ordinary sends to "any printer" or a rack pass the projects' own printers by. A send to an own printer by name
  warns first ("One of the own printers of the project …") in the print dialog, and goes when the operator sends anyway.
- A project with no own printers and no shared printers has no printer at all: its Printers tab says so and
  links to Shared printers. Each tab keeps its place: an action, or an error, comes back to the tab it was sent from.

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
  ready printers that cannot start. Since 1.0.16 (feedback 2026-12-09, item 1) each is a card like a printer's
  (`app/web/attention_web.py`): the project's name (with the part) or the printer's, a short state, and the one
  button that fixes it: **Add a file** (to the part), **Set verdicts** (the plate log, plates without a verdict) or
  **Show the printer** (its own panel on Status); a line of a kind the page does not know yet gets **Open the
  project**. The bullet list and the separate "Open Projects" link are removed. The Attention heading counts printers, as the badge in the menu does; each list has its own count.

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

## Stopped by the printer

When the printer stops a project plate's print by itself or is stopped during it (**paused**, **attention** such
as a filament runout, or **error**), a part of the print may still be on the bed. Decided with the operator
2026-12-09, built in 1.0.12:

- **The plate is marked as stopped**, with the printer's reason: its own message, otherwise its error code,
  otherwise the state. The tile, the project's Overview and Attention show **Stopped: <reason>** with one button,
  **Cleared**.
- **A stop takes the ready flag.** A flag set before the stop goes, at every round and after a restart, so nothing
  is pulled when the printer is idle again.
- **Clearing a stopped printer asks first.** **Cleared**, **Accepted**, **Rejected** and **Ready for projects**, on
  the tile, the Overview and Attention, ask "<printer> stopped during a print: <reason>. Is the plate empty?". Without the confirmation nothing changes: the server refuses a clear without it
  (`"confirm": true` on `POST /api/projects/clear`). Several at once (Select, Attention) skips such printers and says
  how many; they are cleared one by one.
- **A confirmed clear** makes the plate **Rejected** by itself, whichever button was used, clears it and sets the
  ready flag. That flag lasts through the end of this stopped print (aborted on the screen, idle), but not through a
  new stop or a new print. A restart of the app drops it while the printer is still stopped. Nothing is pulled until
  the printer is idle.
- **Resumed after all:** if the same print goes on after a confirmed clear (someone resumed it on the printer), the
  clear is taken back as Undo does: the flag goes, the plate counts as in progress again, and it waits for
  **Accepted** or **Rejected** when it finishes (or is Rejected by itself if it does not). The job's events say so.
  The same happens when the app sees only the end, a finish of that job, without the resume (no contact, the app
  down or restarted): what the plate needs is kept in the database. Until the stopped job has ended, nothing is
  pulled to the printer.
- **The end not seen:** a printer that comes back idle while it still shows the stopped print's name never ends
  that job for the app. Its tile, the Overview and Attention then say **Waiting: the print's end was not seen**,
  with **Cleared**. That asks whether the plate is empty; confirmed, the job ends as unknown, the plate stays
  Rejected, and the printer takes the next plate. **Undo** opens the job again. A printer that shows a finish with
  no job name (a CORE One) and no newer print has finished the resumed print: the job ends as finished and the
  plate waits for **Accepted** or **Rejected**, marked **Check the parts**, since without a name it may also have
  been another print. With a newer print on the printer, nothing ends the stopped job by itself, so **Waiting: the
  print's end was not seen** is offered there too.
- Each confirmation answers only its own question ("stopped", or "the end was not seen"): the server asks again
  when the printer has changed between the question and the answer.
- **A stopped print that ends without finishing** (aborted on the screen, or idle without a finish seen) is
  **Rejected** by itself, like a failed print, even when nobody tapped anything during the stop. A stopped print that
  is resumed and finishes is judged as usual, with **Accepted** or **Rejected**.
- Every Rejected verdict can be changed to Accepted on the job page.
- **Nothing is pulled** to a stopped printer, nor to a printer with a plate that waits to be cleared, whatever its
  ready flag says. The tile says why.
- The door (door-ready) acts only on a finished printer, so it never counts for a stopped one.
- Before 1.0.12 (in 1.0.11) a printer in attention or error offered **Ready for projects** with the stopped print on
  the bed, and a flag from that tap could pull a new plate onto it once the print was aborted on a printer that gives
  no job name. That gap is closed.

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

## The Projects page

Decided with the operator 2026-12-09 (option C as drawn), 1.0.16:

- The page opens with a **card for each active project**, the highest priority first (the order printers pull in).
  The cards are read again every 15 seconds, like the project's Overview. They are built once for the page, its
  live part and every screen in Full screen, away from the event loop, and kept until the next change in the
  database or for 2 seconds (`ProjectService.cards`): with 1000 printers and 50 active projects, about 50 ms.
  Each card has:
  - the name, the reference and the priority, and "140 of 400";
  - one bar with Accepted, in progress and Rejected (Rejected is not counted toward the target, and is shown apart);
  - **Done about**: at today's pace when there is one, otherwise the earliest finish, or why it cannot be said;
  - **Pace**: Accepted parts an hour over the last 24 hours;
  - **Printers**: "x of y printing", with a chip per printer: its percent while it prints, **Clear the plate**, **Needs
    a person**, **Other print**, **Idle** or **No contact** (at most 24 chips; "+n more" opens the project);
  - **Needs a person**, when something does, each with the button that fixes it: **Accepted** / **Rejected** (or
    **Cleared**) for a plate to clear, **Try again** for a printer stopped after three Rejected, **Open the printer**
    for one that is ready but cannot start, **Add a file** for a part without an approved file for a printer type,
    **Set verdicts** for plates without a verdict, and **Choose printers** when no printer works for the project. At
    most six lines; the rest are on the project's page. A viewer sees the lines without the buttons.
- **+ New project** opens the form in place; it is not open by itself.
- **Drafts**, **Paused**, **Finished**, **Cancelled** (each only when there is one) and **Shared printers** are folded
  below the cards. A link to `/projects#ppool` opens Shared printers.

## The project page

The project page opens on **Overview**; **Parts and files**, **Printers** and **Plates** are the other tabs. The
overview (sketch approved by the operator 2026-12-08) is read from the plates and jobs already stored.

At the top, and read again every 15 seconds while the page is open (not while boxes are ticked or a button has the
focus; added 1.0.12 after the operator's walk-through):

- **The status bar:** one bar of the target, Accepted, in progress and left, and the parts on Rejected plates beside
  it, marked as not counted. The line above it says "140 of 400 · 24 in progress · earliest Thursday 14:00" (the
  weekday within the coming week, otherwise the date).
- **Waiting to be cleared (n)**, when a plate of the project waits: one row per printer with its rack, the part and
  parts on the plate, and how long it has waited, the oldest first, with **Accepted** and **Rejected** (**Cleared**
  for a plate that failed by itself). **Select all** and **Accepted (n)** / **Rejected (n)** clear several at once.
  The buttons use the same clear and bulk calls as the tile and Attention, with the same Undo.
- **Printers in the project:** every printer that works for it (its own, and the shared printers while it is
  active), with its rack and whether it is an own or a shared printer, and one state: waiting to be cleared (with the two buttons),
  ready but cannot start (with the reason), stopped for a part after three Rejected (with **Try again**), printing
  (part × parts on the plate, the file, a bar with percent and the finish time), printing something else, ready (the
  next plate comes), idle (with **Ready for projects** when the tile offers it), no contact, or in maintenance.
  Needs a person first (the longest wait first), then printing by least time left, then the rest. A shared printer
  waiting with another project's plate shows that project's name.

Below them:

- **Pace**, good parts in the last 24 hours and the 24 before;
  **Rejected**, the share of plates with a verdict, and how many failed by themselves. **Finished** shows the
  forecast (below), or the date for a done project.
- **Needs a person**: parts without an approved file for a printer type, and plates without a verdict, each with a
  link (plates to clear and printers that cannot start are in the lists above).
- **Good parts per day**: Accepted and Rejected parts per day, from the first day with a verdict (at most 7 days).
- **Parts**: progress and the share Rejected; the worst part is marked.
- **Printers now**: of the printers working for the project, how many are printing, waiting to be cleared, ready but
  unable to start, or off or in maintenance.
- **Most rejected, per printer**, with blocks, and how many printers have no Rejected plate.
- **Material and time so far**: filament, filament on Rejected plates, printer hours, and per good part, from the
  sliced files' estimates (not weighed).

## Forecast and Full screen (phase 3)

Built 2026-12-08; the Full screen boxes in 1.0.16. Simulated.

- **Finished** on the overview and in the Projects list gives two times for an active or paused project:
  - **Earliest:** every printer working for the project prints each part's fastest approved file for its type, one
    plate after another, with no waiting; the parts follow one another. "Cannot be said" when a part has no approved
    file with a print time for any of the printers, or when no printer works for the project; the overview and the
    list say which.
  - **At today's pace:** what is left of the targets at the pace of Accepted parts in the last 24 hours. Without an
    Accepted plate in that time, there is no pace.
- **Active projects**, a box on Full screen ([tiles-and-control.md](tiles-and-control.md#full-screen)), shows one
  active project at a time in large type: name and reference, "140 of 400", the bar, Done about, the pace, "x of y
  printing", and **Needs a person** in yellow when something does. It moves on every 15 seconds (the box's "Change
  every", 5–600) and reads the projects fresh each time; "2 / 5" says where it is. **One project** shows one chosen
  project (or the first active one) the same way, and says so when it is no longer active. Both are offered only
  while Projects is on. Done about is in the screen's own time zone (the cookie `pf_tz`, as in Statistics). A
  screen reader hears only what newly needs a person, not the whole card at every turn.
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

- **A resume and finish the app did not see, then acknowledged on the printer without a job name.** After a
  confirmed stop, if the app sees neither the resume nor the finish, and the printer is acknowledged back to idle
  under no job name, this looks the same as an abort: the plate stays Rejected and the printer takes the next plate.
  Look at the plate when the app has been without contact during a stop.

- **A printer that gives no job name after a confirmed stop** (a CORE One). If it prints again, the app cannot tell
  a resume of the stopped print from a new print started on its screen, and takes it for a resume: the stopped plate
  waits to be cleared again (and is Rejected by itself if that print was not ours). Nothing is pulled onto the bed,
  but the plate needs one more tap.

- **A stop the app did not see.** A plate is marked as stopped only when the app sees the printer paused, in
  attention or in error during the print. A stop and an abort that both happen while the app is down or has no
  contact look like a print that ended unseen: the plate waits with Accepted and Rejected, so look at the plate
  before you tap.

- **The ready flag after a print the app did not see.** The flag remembers the print that had ended when the plate
  was cleared, and is dropped when the printer shows another ended print. If the printer prints the **same file**
  again while the app is down or has no connection, or if the printer does not report the name of the print, the
  app cannot tell the two prints apart: the flag stays, and the printer may pull a plate onto a full build plate.
  Clear the plate in the app before starting anything on the printer's own screen, and look at the printer after
  the app has been down. Accepted by the operator as a known limit (2026-12-08).

