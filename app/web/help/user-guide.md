# User guide

This guide takes you from a newly installed printfarm to daily work with it. It follows the order you meet things in: get in, add the printers, print, and deal with what goes wrong. You do not need to know Linux or networks to follow it.

Words the app uses in a particular way, such as *send*, *transfer* and *hold*, are explained in the [glossary](../../../docs/glossary.md).

| You want to | Read |
|---|---|
| Install printfarm | Two ways, chosen by the printfarm machine (the computer that will run printfarm): it has internet ([Linux](../../../docs/operations/install-linux.md), or [Docker on a Mac or Windows](../../../docs/operations/install-docker.md)), or it has none: [a USB stick](../../../docs/operations/install-usb.md), made by the stick maker on any other computer that is online. Automatic slicing needs Docker, also without a network |
| Use the app | this guide |
| Change how the program runs (ports, login, proxy, slicer) | [operations/configuration.md](../../../docs/operations/configuration.md) |
| Know exactly how a function behaves | the documents in [features/](../../../docs/features/) |

> **Safety.** A 3D printer that prints without anyone watching is a fire hazard. printfarm shows what the printers report, and it can be wrong or late. It is not a safety device.

## 1. Open the app

Open a browser on any device on the same network as the printfarm machine and go to its address. After a USB installation that is `http://printfarm.local`. Otherwise it is `http://<the machine's address>:8000`.

The menu has eight entries, and a ninth, **Projects**, when it is switched on:

| Entry | What it is for |
|---|---|
| **Status** | Every printer as a tile, placed in its rack. This is the page you keep open |
| **Attention** | The printers that wait for a person, with the reason |
| **Files** | The file archive: upload, sort and print |
| **Jobs** | What is waiting, what is printing and what has finished |
| **Projects** | Orders with parts and counts, made by printers that pull one plate at a time. Off until it is switched on under Features |
| **Stock** | Filament and spare parts |
| **Statistics** | How much the farm has printed |
| **Help** | This guide, inside the app. It needs no internet, and it opens at the part about the page you are on |
| **Settings** | Everything you set up once |

On a phone the menu is a bar at the bottom of the screen. Projects, Stock and Statistics are under **More** there, so the bar fits.

### Who can do what

Whoever installed printfarm chose who must log in: nobody, only people outside the local network, or everybody. When nobody logs in, every device on the network is an administrator and can change everything, so choose it only for a closed printer network. An administrator can change it under **Settings › Remote access**; making it less strict asks for your password again. **Nobody** cannot be chosen while access from outside is on, and access from outside cannot be turned on while nobody logs in: together they would let anyone on the internet in. If you lock yourself out, make an administrator on the printfarm machine (`sudo printfarm create-admin`, or the setup code when there is none), log in with it and choose again.

| Role | Can |
|---|---|
| **Viewer** | See status |
| **Operator** | Also send files to printers, control prints, manage projects and clear plates, keep the stock and change a printer's settings |
| **Administrator** | Also add and delete printers and users and change the app's settings |

An administrator adds people under **Settings › Users**, and sets a new password there for someone who has forgotten theirs. There a person's role is changed with the list beside their name and **Save**; the change logs them out, so they log in again with the new role. **Disable** stops someone logging in and can be undone; **Delete** removes the user for good, and what they did stays in the history under their name. A new user with the same name gets nothing of theirs: no notifications, feedback reports or stock changes. The farm always keeps at least one active administrator, and changing or deleting your own account asks you to confirm and logs you out. The first administrator is made during installation. If that was skipped, or the only administrator's password is lost, run one of these on the printfarm machine:

```bash
sudo printfarm create-admin
```

```bash
sudo printfarm reset-password --username admin
```

Both ask for the new password, which must have at least 10 characters. With Docker, the same commands are run in the folder with `compose.yaml` as `docker compose exec printfarm printfarm create-admin`.

Or make the first administrator in the browser: while there is none, the login page has **Make the first administrator**. It asks for a setup code, which only the printfarm machine knows; get it there with

```bash
sudo printfarm setup-code
```

(with Docker: `docker compose exec printfarm printfarm setup-code` in the folder with `compose.yaml`). The code works once, and is gone as soon as there is an administrator.

### Language and theme

**Settings › General** has the language (English, Norwegian or Ukrainian) and a light or dark theme. Both are saved on the device you are using, so the TV on the wall and your phone can differ.

Where people read different languages, an administrator can put a language switch at the top of every page: under **Language** on the same page, tick the languages under **Language switch on every page** and save. The page then says that the switch is on and which languages it offers. Everyone then changes language with one click, on their own device. It is off until two or more languages are ticked.

**Setup wizard.** The first time an administrator opens a new farm, printfarm opens the **Setup wizard**: five short steps for the language, the farm's name, who must log in, the first printers and which parts of the app to use. Every step has **Skip**, and **Skip the setup wizard** leaves everything as it is; the defaults work. Open it again at any time under **Settings › Setup wizard**. It is not the same as a setup file, which adds printers from a file. Until the first things are done (a printer, racks, a print and who must log in), Status shows **Getting started** to administrators, with a link to each; it ticks them off by itself, never shows on full screen, and **Hide** takes it away for the whole farm.

## 2. Add the printers

You do this once per printer, as an administrator, under **Settings › Printers**.

1. **Get the printer onto the network.** "See how to connect a new printer" on the same page shows how for each make. For Prusa printers it also makes the settings file you put on the printer's USB drive.
2. **Register it.** Press **+ Add printer**, choose the make at the top of the form and fill it in:
   - a name, and a short name that fits on a small tile, for example `4-01`
   - the model
   - the printer's IP address or host name. Give the printer a fixed address in your router, so that it does not change
   - **Bambu Lab:** the serial number and the access code. The printer shows both on its screen, and it must be in LAN Only mode with Developer Mode on
   - **Prusa:** the PrusaLink user name and password from the printer's screen
3. **Look at Status.** The printer's tile should show its state within a few seconds. "No connection" or "Access rejected" means the address or the code is wrong.

Access codes and passwords are stored encrypted and are never shown again.

**Many printers at once:** press **Import from file** on the same page. Download the template (Excel or CSV), fill in one printer per row and upload it. Every row is shown as New, Update, Unchanged or Error before anything is saved; **Save** saves the rows without errors. A printer that is already here is updated, and an empty cell keeps what it has. The link **Printers already in printfarm (.xlsx)** (or CSV) gives the template filled with your printers, for changing many at once. Delete the file when you are done: it holds the access codes.

**Working with several printers:** tick them in the list (**Select all** takes the printers the search and filters show), and choose what to do in the bar above the list: **Archive**, **Move** to a rack, **Export chosen** or **Delete**. On a phone the bar sits at the bottom of the screen while something is ticked, with the rest behind **Actions**. Search by name; **Filter** narrows the list by brand and model, rack or row (or "Not in a rack") and state (connected, not connected, needs a look because of a changed certificate or a wrong access code, archived), and shows how many filters are on. **Sort** orders the list by name, rack and position, model or last contact. **Details** on a row shows the address, the masked serial number, whether the access code is stored, the certificate and the firmware; **Edit** changes the printer.

**A printer you no longer use:** tick it and press **Archive**. The app stops connecting to it and it leaves Status, but its jobs and statistics are kept. Archived printers are in their own part at the bottom of the page; tick one there and press **Restore** to bring it back. **Delete** removes printers for good, with their access codes: it first shows how many and which, and deletes only when you confirm. A printer that is printing is marked: its print goes on, but printfarm no longer follows it. Past jobs stay in the job history.

**Moving printers to another farm:** tick them on the same page, press **Export chosen**, give a passphrase and press **Export chosen** again. The file has their addresses and access codes. On the other farm, import it under **Settings › Backup**. Until you archive them here, both farms connect to them and can send them jobs: archive them as soon as they have moved.

Tick **Read-only** for a printer the app should watch but never send anything to. Some models are always read-only until they have been tested; the page lists them, and [compat-matrix.md](../../../docs/compat-matrix.md) has the details.

### Racks

A rack is a group of printers that stand together. Make racks under **Settings › Racks** with **New rack** at the top, and drag the printers into place from the list of printers not in a rack, which stays beside the racks on a wide screen. The pencil button on a rack changes its name and columns, and deletes it. The Status page then shows the printers the way they stand in the room, and a start rule can apply to one rack.

A rack can have levels, one for each shelf. Level 1 is the bottom shelf, and the page shows it at the bottom, as the rack stands. Drag a printer to the level it stands on and to its place in the row; the others move along, so a level never has gaps. Drop a printer on "New level" to start a shelf above the others. Without a mouse: tap a printer and then tap where it goes, or choose it with Enter and move it with the arrow keys. The level and the place can also be typed on the printer's own page.

On the Status page a rack with levels has one row per level, the top level first. Where a level has fewer printers than the longest one, the rest of the row is shown as empty places. The map draws such a rack from the front in the same way. A rack without levels is laid out by its number of columns, as before.

To tell the racks apart at a glance, **Colours** at the top of **Settings › Racks** gives each rack, or each row when rows are on, a colour of its own on Status, on full screen and on the map: a stripe along the rack and a square by its name. The six colours keep clear of the state colours and repeat after the sixth. It is off until you choose it, and the name always stands beside the colour.

#### Rows of racks

When the racks stand in rows in the room, the app can show them that way. Rows are off until an administrator ticks **Rows of racks** under **Settings › Features**; with the box empty, nothing in the app mentions rows.

With rows on, **Settings › Racks** shows the racks row by row, side by side as they stand, and the racks in no row last, each with a list to put it in a row. Make a row with **New row** at the top. On a rack in a row, ← and → move it left or right and × takes it out of the row; ↑ and ↓ beside a row's name move the row, and its pencil button renames or deletes it. A rack stands in one row or in none, and deleting a row does not delete its racks.

What rows change:

- The Status page shows each row with its name, the racks of the row side by side, from left to right. Racks in no row come last, under "Not in a row". On a narrow screen the racks of a row wrap below each other.
- The filter and full screen list the rows before the racks, so a screen can show one row. "One rack at a time" becomes one row at a time.
- The print dialog has a box per row that ticks every printer in the row that can take the job now, and "Any free printer" can be limited to a row.
- On the map, **Place by rows** in edit mode lays the racks out row by row. Nothing is saved until you press Save.
- The order used everywhere, also by "Any free printer", is row by row, then the racks in no row.

## 3. The Status page

Each tile is one printer. Its colour and text show the state:

| State | Meaning |
|---|---|
| **Idle** | Ready for a print |
| **Printing** | Printing, with progress and the time it ends |
| **Paused** | Paused, by a person or by the printer itself |
| **Finished: remove the print** | The print is done and the part is still on the plate |
| **Error** | The printer reports an error |
| **Start unclear** | The app sent a start and could not confirm what happened. It waits for a person |
| **No connection** | The app cannot reach the printer |
| **Access rejected** | The printer refused the access code or password |
| **In maintenance** | A person has taken the printer out of use |
| **Unknown** | The printer has not reported its state yet |

A value the printer has not reported in this connection is shown as **unknown**. The app never guesses. When a connected printer has sent no news for a while, its tile says when it was last heard from, "last seen 14:02", and the values from then are dimmed.

Every tile size reads in the same order: the name and the model at the top, then the state, then the job and its progress (or the error, or the last print), and at the bottom the nozzle and the loaded material, for example "0.4 · PETG".

- S writes the model as a short label in the top-right corner, for example "P2S" or "C1L" (CORE One L); rest the pointer on it for the full model. A print shows the bar and "38 %  27 min  19:12".
- M has a picture of the printer in the corner and the model under the name, then the job, the bar, and "38 %  27 min  19:12  93/240" (the last numbers are the layers).
- L adds the picture of the plate beside the job, the temperatures of the nozzle, the bed and the chamber ("–" when the printer has none), the spools of the AMS in use with the one in use framed ("+1 AMS" when there are more; "External spool" without an AMS), and one small line with the operating hours, "In maintenance" when the printer is set to maintenance and not printing, and the last contact when it is more than two minutes ago.
- Without a picture of the plate the text takes the whole width; when the app does not know the loaded filament, the spools line says so.
- Every size starts the bottom line with a Wi-Fi symbol: one, two or three arcs for a weak, fair or strong signal, struck through when the app has no connection to the printer. Rest the pointer on it for the words.
- A warning from a printer that goes on printing, or stands idle, is written in short yellow text under the job; the whole text and the code are in the printer's panel.
- XL shows the same in two columns, with the temperature graph of the last 30 minutes beside the job.

The dot after the name has the state's colour; rest the pointer on it for its name. A printer paused by a person keeps its bar, in yellow, with "Paused" where the end time would be. A printer that stopped for an error shows the error itself in red, for example "Paused: AMS slot 2 is empty", or only its code when the app has no text for it ("error 0300-8000"); rest the pointer on it for the whole text and the code. An idle printer says what it printed last, "Last: benchy", and on L and XL also how it ended, "finished 14:02", "stopped" or "failed", with the plate picture when the app still has it; the line is left out when the app does not know.

Click a tile to open the printer: temperatures, material, the job, error texts and the buttons for that printer. The tile itself has one button for the most likely next step: **Pause**, **Resume**, **Details** (on a printer with an error; it opens the printer and never resumes it), **Start …** or **Print**. A printer with a camera has a camera button beside it, on M, L and XL.

Useful on this page:

- **Filter** and the search field narrow the page down to a model, a rack, a material, a nozzle or a name.
- The bottom line of each tile shows the nozzle and the loaded material, for example "0.4 · PETG"; with an AMS the tray in use, or "AMS" when none is.
- **Select** lets you tick several printers and pause, resume, release or set them to maintenance together.
- **Full screen** fills a screen on the wall: everything at once, one rack at a time, or a map of the room. With everything at once the racks stand side by side and wrap like text, so the tiles are as large as the screen allows. What does not fill the screen stands in the middle of it.
- **Tile size** goes from S to XL.

## 4. Print a file

### Put the file in the archive

Open **Files** and choose **Upload** at the top right, or drop a file anywhere on the page. The app takes sliced files (`.gcode.3mf` from Bambu Studio or OrcaSlicer, `.bgcode` and `.gcode` from PrusaSlicer). It reads which printer model, nozzle and material the file was made for, and shows that next to the file.

Where the full OrcaSlicer runs beside printfarm, **Open OrcaSlicer** is at the top of the page. In OrcaSlicer the archive is the folder `printfarm › archive`: open files from there. Save in `printfarm` or in one of the archive's folders, and the file shows up here a few seconds later, marked "From OrcaSlicer".

**Filter** next to the search field narrows the archive down to a model, a material, a nozzle or a print time, and holds the sort: choose, then press **Apply**. The button shows how many filters are on. A file stays in the archive and can be printed as many times as you like. Folders keep the archive tidy. A deleted file goes to the trash and can be restored until the trash is emptied.

### Straight from OrcaSlicer on your PC

When an administrator has switched on **Slicer link** (Settings › Features), OrcaSlicer on a PC on the local network can send to printfarm as to a print server:

1. Open **Settings › Slicer link** and press **Make a key**. The key stays the same, and stays on that page, until someone presses **Revoke the key**. With login off, everyone who uses printfarm shares the one key.
   The same page offers **Ready profiles for OrcaSlicer**: download one, or all of them, and open it in OrcaSlicer with File › Import › Import Configs. The printer "printfarm P1S 0.4 nozzle" is then in OrcaSlicer's printer list with the address and your key in it, and you can skip step 2. A profile file holds the key: give it only to those who may send to the farm.
2. To set it up by hand instead: in OrcaSlicer, press the connection button beside the printer's name. Choose host type "Octo/Klipper", paste the address for the printer's model from the page, and paste the key as the API key. Press "Test". For a Bambu printer, first tick "Use 3rd-party print host" in the printer settings and save that as a preset of its own.
3. Slice and press "Print" in OrcaSlicer. "Upload" puts the file in the archive. "Upload and Print" also sends it to a free printer of that model, through the queue and with the same checks as Print in the app.

If no printer is free, or printfarm would have asked you to confirm something, the file stays in the archive and OrcaSlicer shows why. Send it from the app then.

If a PC is lost or a person leaves, press **Revoke the key** and make a new one; every OrcaSlicer then needs the new key or new profile files. An administrator can revoke anyone's key on the same page.

The other way: **Open in OrcaSlicer** on a file's page opens that file in OrcaSlicer on the PC you are sitting at.

### Send it

**To send is to start.** A file you send starts printing as soon as the printer is ready. Check the plate before you send.

1. Tick the file and choose **Print**.
2. Choose where it goes:
   - **Any free printer**: the app picks the first idle printer the file fits. Set **Quantity** to print more than one: the app sends one part each to that many free printers now, and says how many went if fewer were free. Nothing waits for the rest.
   - **Specific printers**: tick one or more. Each gets its own copy. The box beside a rack's name ticks every printer in that rack that can take the job now.
3. Press **Print**.

Only printers the file fits are shown. A file made for another model or nozzle is not sent to the wrong printer.

You can also start from the printer: open its tile and choose "Print on this …".

### When the app asks "Are you sure the printer is ready?"

The app asks before it sends when something suggests the printer is not ready. The usual reason is that the last print finished and the part may still be on the plate. Others are an error code on the printer, a last print that stopped early, or material that does not match.

Go and look at the printer. Then choose **Send anyway**, or **Back**.

### The door says the plate is cleared

On an H2S or P2S the app can see the door. With "The door means the plate is cleared" on, opening the door after a finished print, taking the part off and closing it tells the app the plate is empty: the tile says "Cleared by the door 14:02", and the app no longer asks whether the part has been removed. The door must be open for at least 5 seconds. For 30 seconds the tile has **Undo**, in case you only looked.

It is off until you turn it on: for a whole printer type under **Settings › Start rules**, or for one printer in its settings, which can also turn it off for that printer alone. The printer itself does not check that the plate is empty, so a door opened and closed with the part still inside starts the next print onto it. If the printer shows another finished print than the one the door cleared (it printed while the app was away), the app asks about the part again.

### Files that do not fit

When automatic slicing is set up, the app can slice a model (STL or a 3MF project) for the printer it is going to, and "Slice for …" makes a version for another model or nozzle. The slice form has the same **Print quality** and **Adjust**; with nothing chosen, each model uses its default from Settings › Slicing. Without it, slice the file yourself and upload the result. See [features/slicing.md](../../../docs/features/slicing.md).

When Settings › Slicing says the slicer is too old (a farm set up with Docker before 1.0.12), Standard still slices, but Strong, Fast, Fine detail where it adds thinner layers, and Adjust fail until the slicer is moved. In `compose.yaml`, change the slicer's line `image: printfarm-slicer:<version>` to `image: ghcr.io/graabror/printfarm-slicer:1.0.13` and remove `pull_policy: never` under it. Then, with internet: `docker compose --profile slicer pull` and `docker compose --profile slicer up -d`. Without internet (the release download has no slicer file): `docker pull --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:1.0.13` (`linux/arm64` for an arm64 farm such as a Raspberry Pi: the farm's architecture, not that machine's) and `docker save` on a machine with internet, and `docker load` on the farm; then put the OrcaSlicer AppImage named in `slicer.lock` in `./slicer-data`, and start the slicer as above. The update itself never changes the slicer.

Every place in the app that takes a file also takes files dragged onto it.

## 5. Follow the jobs

**Jobs** has four tabs:

- **Waiting**: files that are sent and have not started yet. The queue keeps trying until they start. An operator can move them up or down, or cancel them. A send that has waited one hour for its printer (no contact, or the wrong material loaded) is cancelled by the app, so it cannot start long after anyone looked at the plate. The file stays under Files: send it again when the printer is ready.
- **Active**: what is being transferred or printed now.
- **Finished**: what has ended, and how.
- **Hidden**: finished jobs you have put away.

A send can wait for an ordinary reason. The line says which: the printer is still printing, the file is being transferred, or a start rule holds it back for a few minutes so that not all printers heat up at once.

To stop a print, open the printer and choose **Cancel print**. A cancelled print cannot be resumed.

## 6. When something needs a person

The menu shows a number next to **Attention** when a printer waits for you. The page groups the printers by reason, and each line says what to do. Press a group's heading to fold it; its count stays in view. A large group of printers with no contact starts folded. Each device remembers which groups you folded, and a folded group stays folded when new printers come into it.

### A printer is held

The app *holds* a printer when it cannot be sure the next print is safe to start. For example: the last job failed or was cancelled, the printer refused a start, a start stopped right away, or the outcome is unknown. A held printer starts nothing, and its waiting sends stay in the queue.

1. Go to the printer. Read the reason on the tile or under Attention.
2. Clear the plate and fix what was wrong.
3. Choose **Release**. With the door signal on, opening the door for the plate and closing it again releases a printer held after a failed, cancelled or stopped job, 30 seconds after the door closes. The queue goes on when the printer is ready. **Force start** starts the next waiting job now, past the start rules. Use it only when you stand by the printer.

### A file is on the printer but did not start

When a transfer failed, or the printer refused the start, the job stays under Jobs with the reason. Open the job. "Transfer to printer" copies the file again without starting, and "Start print" starts it when you have checked the printer. The tile shows **Start …** for the same job.

### Start unclear

The app sent a start and lost the answer. It does not send again, because that could start a second print on top of the first. It compares with what the printer reports, and when that does not settle it, it asks you. Look at the printer and follow the text on the tile.

### No connection or Access rejected

- **No connection:** is the printer on, and on the network? Has its address changed? Correct the address under Settings › Printers.
- **Access rejected:** the access code or password has changed on the printer. Enter the new one under Settings › Printers.
- **Certificate changed** (Bambu Lab): the printer shows another certificate than when it was registered, and the app does not connect. This happens after a firmware update or a reset. When you know the reason, an administrator chooses "Accept new certificate" under Settings › Printers.

### An error on the printer

The tile shows the error's text, or its code when the app has no text for it. **Details** opens the printer with the whole text and the code. Texts for Bambu Lab printers are added under **Settings › Error codes**.

### Maintenance

Select a printer and choose "Set to maintenance" to take it out of use. The queue leaves it alone until you choose "Maintenance done".

## 7. Projects

A project is one order: one or more parts, each with a **Target count** ("400 brackets"). Switch it on under **Settings › Features**; then **Projects** is in the menu. The design, with every rule, is in [features/projects.md](../../../docs/features/projects.md).

1. **New project:** a name, a reference (an order number) and a priority: High, Medium or Low. It starts as a draft.
2. **Parts:** add each part with its target count. Then drag files onto the part, one or several at once: a source file (STL or 3MF) is sliced for every printer type the project uses, with the material you choose, and a 3MF project keeps its own settings for the same printer brand; a finished sliced file is used for its own printer type. Check **Parts per plate** and the settings in the table, and press **Approve** (or **Approve all alike**). Automatic slicing needs the source file: finished G-code only fits the printer type it was sliced for. To say how the part should come out, open **Print quality** on the part and choose **Standard**, **Fine detail**, **Strong** or **Fast**: the app picks each printer type's own profile for it and shows which. **Adjust** sets your own layer height, walls, infill, supports and brim on top, and **Advanced** chooses an exact profile for one printer type. The files are kept in the file archive under `projects/<reference>/<part>`.
3. **Printers:** on the **Printers** tab, press **Choose printers…**. Tick rows, racks or single printers in the tree (filter by model, nozzle or name), and see what is chosen on the right. Reserved for the project means only it uses them; **Pool (all projects)** is shared by every active project, the highest priority first. A whole rack or row also takes printers added to it later. **Choose on Status…** lets you tick printers on the Status page instead and bring them back. Press **Save**.
4. **Activate.** If a project with a lower priority has started, you choose: **Jump ahead**, or let it finish first.

A project opens on **Overview**. At the top a bar shows Accepted, in progress and left of the target, with the parts on Rejected plates beside it (they do not count), and when the project can be finished at the earliest. Under it, **Waiting to be cleared** lists the project's printers with a finished plate, with **Accepted** and **Rejected** on each and **Select all** to clear several at once, and **Printers in the project** lists every printer that works for it: what it does, the part and file, and how far the print has come and when it is done. Printers that need a person come first. The lists update by themselves. Further down: the pace, the share Rejected, what else needs a person, and filament and printer hours so far. In the wall view the Status page shows a band with each active project's progress, how many of its printers wait to be cleared, and the finish time. The other tabs hold the parts and files, the printers and the plates.

The app does not push plates to the printers. A printer pulls the next plate when its plate has been cleared:

- When a project plate is finished, the tile says "Clear the plate". Empty it, and tap **Accepted** if the parts are good or **Rejected** if not. That one tap counts the parts, releases the printer and lets it pull the next plate after 10 seconds. **Undo** in the message takes it back within those 10 seconds.
- A print that failed or was cancelled is Rejected by itself: the tile shows one button, **Cleared**.
- A print the printer stopped (paused, a filament runout, an error) shows "Stopped: <reason>" and **Cleared**. The app asks first whether the print has been aborted and the plate emptied, and the plate counts as Rejected; nothing is sent to the printer while it is stopped. If the print is resumed and finishes, you judge it as usual.
- A printer that has no plate to judge (a new one, or after other work) gets **Ready for projects**.
- Several at once: **Select** on the Status page, tick the printers, and press **Accepted** or **Rejected** in the bar; or tick them under **Waiting to be cleared**, on the Attention page or on the project's Overview.
- Three Rejected in a row for a part on one printer stops that printer from pulling the part; **Try again** on the tile or the project page lets it try again.
- Started again on the printer's own screen without a tap: a finished plate is counted as Accepted (assumed), and the new print is followed as a plate when the printer tells which file it is (Bambu Lab).
- A wrong verdict is changed on the job's page; a wrong count is adjusted on the part, with a reason. The project is **Done** by itself when every part has its count.

## 8. Stock

**Stock** has two tabs, **Filament** and **Spare parts**. Add what you have with "+ Add", with a location and a number. Set "Warn below" and the list marks an item **Low** when it runs down. How the stock follows what the printers use is described in [features/stock.md](../../../docs/features/stock.md). A long list shows 200 lines at a time; search or filter to find an item, or press "Show 200 more" under the list.

## 9. Keeping printfarm running

These are for the administrator. Each is one page under Settings, where the pages stand in groups by what you come to do: **Printers and racks** (printers, racks, error codes, firmware, power), **Printing** (start rules, slicing, slicer link), **People and access** (users, remote access, notifications), **Add-ons and features** (features, add-ons) and **Running the farm** (update, backup, texts, log, feedback, about). **General**, at the top, is for the device you are using. To find a setting by name, type a word in **Search settings** above the menu: it lists the pages that have it.

| Page | What you do there |
|---|---|
| **Backup** | A backup is made every night at 03:00, and the last 14 are kept. "Back up now" makes one at once. Download a backup now and then and keep it somewhere else: a backup on the same machine does not help when the disk fails. **Delete** beside a backup asks first, and says so when it is the newest one or has the key; **Delete older backups** takes a number of days or a date, shows which would go and how much space that frees, and keeps the newest backup, and those with the key unless you tick them too. Each deletion is written to the log |
| **Update** | Upload an update file, or put it on a USB stick. **Look for new versions** is off until you choose Stable or Beta: the app then asks GitHub once a day, tells you when a version is available and lets you download it. Update files that are no longer newer than the running version are removed automatically. The app checks the file's signature and installs nothing until you press **Install**. It makes a backup first. Prints in progress continue; the Status page is away for up to two minutes. See [operations/update.md](../../../docs/operations/update.md) |
| **Features** | Parts of the app you can switch on or off, listed below |
| **Setup wizard** | The five steps a new farm starts with (see the start of this guide), to go through again. Each step can be skipped |
| **Add-ons** | What can be installed beside printfarm (automatic slicing, the full OrcaSlicer in the browser): what it gives, its size, what is fetched and from where, and whether it is installed. To add one, it gives the line to paste in a terminal on the printfarm machine, or the way with a USB stick; the app itself installs nothing |
| **Start rules** | How many printers may start or heat up at the same time, for the whole farm and per rack. Use it when many printers share a power circuit. Also how long a send may wait for its printer before it is cancelled (60 minutes; 0 means never), and for which printer types the door means the plate is cleared (off; the door must be open 5 seconds) |
| **Notifications** | Messages inside the local network when a print finishes or a printer needs attention |
| **Users** | People and their roles: add, change the role, disable or delete someone, and set a new password for someone who has forgotten theirs |
| **Remote access** | Whether the app can be used from outside the local network, and who has logged in from there |
| **Firmware** | Which firmware the printers run and which version you have approved. Off until you switch it on under Features |
| **Power** | Relays that switch the power to a printer or a rack. Off until you switch it on under Features |
| **Slicing** | The slicer service, and per model and nozzle the default print quality, which filament profile slices each material ("PETG → Bambu PETG Basic"; the material itself comes from the print or the loaded filament) and the process profile. Also OrcaSlicer in the browser |
| **Slicer link** | Your key and the addresses for sending files straight from OrcaSlicer on your PC. Off until it is switched on under Features |
| **Texts** | Change any text in the app, per language. Your changes survive updates |
| **Log** | What the app and the users have done |
| **Feedback** | Notes and error reports written with the Feedback button |
| **About** | The version and the licence |

### Features you can switch off

**Settings › Features** lists the parts of the app that not every farm needs. Tick the ones you use and press Save. A part that is off is hidden: it is out of the menus, and its pages cannot be opened. Nothing it has stored is deleted, so it is all there again when you tick the box.

| Feature | When it is off | To begin with |
|---|---|---|
| **Rows of racks** | Racks are shown one by one, and nothing mentions rows | Off |
| **Projects** | The Projects page is out of the menu, and printers pull no plates. Projects that were active are kept as they are | Off |
| **Stock** | The Stock page is out of the menu | On |
| **Statistics** | The Statistics page is out of the menu. The log is kept, so the numbers are complete when you switch it on | On |
| **Slicing** | The Slicing page, the slicing part of a file's page and the link to OrcaSlicer are gone. Files that are already sliced print as before; a file that must be sliced for a printer cannot be sent to it | On |
| **Slicer link** | OrcaSlicer on a PC cannot send files to the app, and "Open in OrcaSlicer" is gone. Keys that are made are kept | Off |
| **Firmware** | The Firmware page is out of Settings | Off |
| **Power relays** | The Power page is out of Settings. A relay that is set up keeps its settings | Off |
| **Feedback button** | The Feedback button at the top of every page is gone. The list of reports under Settings stays | On |

Sign-in, roles, the log, backup, update and the questions the app asks before a start are not features, and cannot be switched off.

### Moving to a new machine

**Settings › Backup** restores a backup on the new machine. With the simple installation, the USB installer also offers to restore a backup it finds on the stick. Use a passphrase when you make a backup you carry around: it then includes the key that opens the printers' access codes, encrypted.

### Reporting a problem

The **Feedback** button is on every page, unless an administrator has switched it off under Settings › Features. Write what you did and what happened. The app attaches the page, the version, the printers on the page and the latest errors from the log. It never attaches addresses, serial numbers or access codes.

printfarm sends nothing by itself. Reports stay on the printfarm machine until an administrator exports them under **Settings › Feedback** as a ZIP file. When the machine has no internet, carry the file on a USB stick to one that has, and attach it to an issue at <https://github.com/graabror/printfarm/issues>.

The list has three tabs: **New**, **Done** and **All**. An administrator's export marks a report done, and so does **Mark as done**. A user's own download under **My feedback** is only a copy for that user: the reports stay new for the administrator. A report that was exported is deleted from the app a number of days after the export (30 unless an administrator sets another number on the page); one opened again, or never exported, stays.

An administrator can turn the button off on the same page.

## 10. Making it your own

printfarm is meant to work as installed. When you need more, these are the places:

- **Login, ports, a reverse proxy, a slicer on another machine:** [operations/configuration.md](../../../docs/operations/configuration.md) lists every setting.
- **Installing on many machines, or without a keyboard:** the same page, "Installing without a person at the keyboard".
- **Docker:** [operations/docker.md](../../../docs/operations/docker.md), and [operations/ghcr.md](../../../docs/operations/ghcr.md) for images from ghcr.io.
- **The same set-up on several farms:** Settings › Backup has "Move the setup to another farm", which carries printers, racks, rules, users and texts in one file.
- **Your own wording:** Settings › Texts.
- **Access from outside:** [features/camera-and-remote.md](../../../docs/features/camera-and-remote.md).
- **Which printers are supported:** [compat-matrix.md](../../../docs/compat-matrix.md).

## If you are stuck

| What you see | Try |
|---|---|
| The page does not open | Is the device on the same network as the printfarm machine? Try the machine's IP address instead of its name |
| "No connection to the server" at the top of Status | The printfarm machine is off or restarting. The printers keep printing |
| A printer is missing from the print window | The file does not fit it. "Show all" shows the printers that were left out, and why |
| A send does not start | Open Jobs › Waiting and read the line. Then look under Attention |
| The app shows a start that did not happen, or the other way round | Trust the printer. Look at it, then follow "Start unclear" above |
| Forgotten password | An administrator sets a new one under Settings › Users. If no administrator can log in, run `sudo printfarm reset-password --username <name>` on the printfarm machine |
