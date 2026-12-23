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

Open a browser on any device on the same network as the printfarm machine and go to its address. The installer shows it at the end, for example `http://printfarm.local:8000` or `http://<the machine's address>:8000`. Use the address with numbers when `printfarm.local` does not open.

The menu always has Status, Attention, Files, Jobs, Help and Settings. Projects, Stock and Statistics are there when an administrator has switched them on under **Settings › Features**; a new installation starts with them off. **Records** is there while Quality records is on (see [Features you can switch off](#features-you-can-switch-off)).

| Entry | What it is for |
|---|---|
| **Status** | Every printer as a tile, placed in its rack. This is the page you keep open |
| **Attention** | The printers that wait for a person, with the reason |
| **Files** | The file archive: upload, sort and print |
| **Jobs** | What is waiting, what is printing and what has finished |
| **Records** | Quality records: the prints recorded to qualify a file, and their reports |
| **Projects** | Orders with parts and counts, made by printers that pull one plate at a time |
| **Stock** | Filament, printer parts, consumables and tools |
| **Statistics** | How much the farm has printed, and how many objects, where the file says |
| **Help** | This guide, inside the app. It needs no internet, and it opens at the part about the page you are on |
| **Settings** | Everything you set up once |

On a phone the menu is a bar at the bottom of the screen. Projects, Stock and Statistics are under **More** there, so the bar fits.

### Who can do what

A new farm lets in only the local network, and devices there need no login. An administrator can change it under **Settings › Remote access** (and in the setup wizard), with two questions. **Access from outside the local network**: **Off**, only devices on the local network can connect, and those outside are refused, also when logged in; **On**, users outside log in with their own account. **On the local network**: **No login**, every device has full administrator access and can change everything, so use it only on a closed printer network; **Login required**, access depends on each user's role. With **Login required**, a TV or wall screen needs a user of its own too, for example a viewer. Under the questions the page shows what your answers give. Dropping the login on the local network asks for your password again. Inside or outside goes by the device's address: a VPN that gives its devices private addresses is the local network. The page shows how your own device counts. If you lock yourself out, make an administrator on the printfarm machine (`sudo printfarm create-admin`, or the setup code when there is none), log in with it and choose again.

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

Or make the first administrator in the browser: while there is none, the login page has **Make the first administrator**. On a new farm, a device on the local network opens **Make the first administrator** before anything else, whether or not the local network needs a login: the language is chosen at its top, it has no Skip, and the setup wizard follows. On a new farm, with no account at all, a device on the local network makes it without a code: the first person to do it is the administrator, so do it right after the installation. Every other time (from outside the local network, or when the farm has accounts but no active administrator) it asks for a setup code, which only the printfarm machine knows; get it there with

```bash
sudo printfarm setup-code
```

(with Docker: `docker compose exec printfarm printfarm setup-code` in the folder with `compose.yaml`). The code works once, and is gone as soon as there is an administrator.

### Language and theme

**Settings › General** has the language (English or Ukrainian) and a light or dark theme. Both are saved on the device you are using, so the TV on the wall and your phone can differ.

Under **This device** the same page also has:

- **Start page when the app opens**: Status, Attention, Files, Queues or Jobs.
- **Notifications**: tick **Show notifications on this device**, and the browser asks whether the site may show them. Then choose when: a printer needs attention, a print finishes, a print fails or is cancelled, or a printer goes in or out of maintenance. They arrive only while the Status page is open in a tab. If the browser has blocked them, allow them in the browser's own settings. Messages to a receiver elsewhere are under **Settings › Notifications**.
- **Status on this device**: the tile size.
- **Background messages**: **Show what the app does in the background** shows short messages, such as a start sent or a transfer that failed. Messages about printers that need you are always shown.
- **Set up as a wall screen**: small tiles, Status as the start page and no notifications, for a TV. Full screen is started from its button on Status.
- **Reset this device…** removes every choice on this device: theme, start page, notifications and full screen.

**Custom** beside System, Light and Dark gives the app your own colours. Pick a ready palette or choose four colours: background, surroundings (panels and menus), tile surface and accent. **Advanced** also lets you choose the rack plane, edges, muted text and the colour of each state. The app works out the rest, so every text stays readable. If a chosen colour has to be made a little lighter or darker for that, it says so under the pickers. It also says when two state colours look alike, for everyone or for people with a colour vision deficiency. The tiles always say the state in words as well. **Try on the wall** shows the colours on Status first, with **Keep** and **Cancel** at the top. **Use on this device** keeps them. **Reset to standard** goes back to the app's own colours. An administrator can also choose **Use for the whole farm**: every screen that never chose a theme, such as a TV, then gets those colours.

Where people read different languages, an administrator can put a language switch at the top of every page: under **Language** on the same page, tick the languages under **Language switch on every page** and save. The page then says that the switch is on and which languages it offers. Everyone then changes language with one click, on their own device. It is off until two or more languages are ticked.

**Setup wizard.** The first time an administrator opens a new farm, printfarm opens the **Setup wizard**: five short steps for the language, the farm's name, who must log in, the first printers and which parts of the app to use. Every step has **Skip**, and **Skip the setup wizard** leaves everything as it is; the defaults work. Run it again at any time with **Run the setup wizard again** on **Settings › About and setup**; what you have set up is kept. It is not the same as a setup file, which adds printers from a file. Until the first things are done (a printer, racks, a print and who must log in), Status shows **Getting started** to administrators, with a link to each; it ticks them off by itself, never shows on full screen, and **Hide** takes it away for the whole farm.

## 2. Add the printers

You do this once per printer, as an administrator, under **Settings › Printers**. printfarm works with **Bambu Lab** printers in LAN Only Mode and **Prusa** printers with PrusaLink, and nothing else. Other makes (Creality, Elegoo, Klipper or Moonraker printers and others) are not supported.

1. **Get the printer onto the network.** **Connect a new printer** in the first setup shows how for each make. Later, while Settings › Printers is still empty, the line "Printer not on the network yet? See how to connect a new printer" there opens the same page; once you have printers it is at the address `/admin/printers/setup`. For Prusa printers it also makes the settings file you put on the printer's USB drive.
2. **Register it.** Press **+ Add printer**, choose the make at the top of the form and fill it in:
   - a name, and a short name that fits on a small tile, for example `1-01`
   - the model. A Bambu Lab printer names its own model; if it names another model the app knows, the app corrects the model by itself as soon as the printer is idle and nothing is on its way to it, and the printer's panel says so for a day
   - the printer's IP address or host name. Give the printer a fixed address in your router, so that it does not change
   - **Bambu Lab:** the serial number and the access code. The printer shows both on its screen, and it must be in LAN Only mode with Developer Mode on
   - **Prusa:** the PrusaLink user name and password from the printer's screen. Keep a USB stick in the printer: printfarm puts the files there and starts them from it
   - Press **Test connection** before you save. It tries what is in the form without saving, and says whether the printer answers or which part of the login was refused
3. **Look at Status.** The printer's tile should show its state within a few seconds. "No connection" or "Access rejected" means the address or the code is wrong.

Access codes and passwords are stored encrypted and are never shown again. Only an administrator can change a printer's address, and a new address needs the access code or password again; without it the stored one is removed, so it never goes to another machine.

**A printer that gets a new address:** only an administrator can change the address under **Edit**. Enter the access code or password again in the same form: a new address never keeps the stored code, so that it is not sent to whatever answers there. Saved without the code, the printer shows the code as missing until you enter it. The change is recorded in the log with the old and the new address. An operator can edit everything else about a printer.

**Many printers at once:** press **Import from file** on the same page. Download the template (Excel or CSV), fill in one printer per row and upload it. Every row is shown as New, Update, Unchanged or Error before anything is saved; **Save** saves the rows without errors. A printer that is already here is updated, and an empty cell keeps what it has, except the code of a printer whose address changes: give it in the row, or it is removed and the check says so. The link **Printers already in printfarm (.xlsx)** (or CSV) gives the template filled with your printers, for changing many at once. Delete the file when you are done: it holds the access codes.

**Labels for the printers:** **Print labels** on the same page makes a sheet of labels to stick on the printers: the name, the model, the place in the rack, the nozzle and a QR code that opens the printer in printfarm on a phone. Choose all printers, a rack, a row or some of them (also from the ticked printers under **Actions**, or **Print label** on a printer's Edit page), tick what goes on the label (a colour band per rack or per model too), and choose A4 or a label printer size, or your own size in mm. The serial number and address are off unless you tick them; the access code is never printed. In the print dialog choose 100 % scale, no margins and no headers. More in [features/printer-labels.md](../../../docs/features/printer-labels.md).

**Finding printers:** the list has one line per printer: name, model, place, connection and last contact. Above it:

- **All**, **Needs a look** (a changed certificate or a wrong access code), **Not connected** and **Archived**, each with how many printers it holds. One click shows only those.
- The search box finds a name, short name, model, brand, rack or row. It never searches addresses or serial numbers.
- **+ Filter** narrows the list by brand and model, by row, and by rack or "Not in a rack", with how many printers each choice would show. Choose as many as you like: within one kind any of them counts (rack A or rack B), and the kinds together must all fit (rack A and a Bambu Lab printer). Each filter is then shown as a chip; × removes it and **Clear all** removes them all.
- "Showing 37 of 1000 printers" says how many the search and filters leave.

Click a column heading to sort by it, and again for the other direction: name (3B-9 comes before 3B-10), model, place, connection or last contact. Sorted by place, a thin line names each rack where it begins. On a phone the sort is a menu above the list. The search, the filters and the sort are kept in the page's address, so **Back** and a bookmark keep the view. A printer's connection, firmware and whether its access code is stored are at the top of its **Edit** page, above the address and serial number.

**Working with several printers:** tick them in the list (the box in the heading ticks the printers the search and filters show), and choose what to do in the bar above the list, which stays at the top while you scroll: **Archive**, **Move** to a rack, **Export…** or **Delete**. On a phone the bar sits at the bottom of the screen while something is ticked, with the rest behind **Actions**.

**A printer you no longer use:** tick it and press **Archive**. The app stops connecting to it and it leaves Status, but its jobs and statistics are kept. Click **Archived** above the list to see them; tick one and press **Restore** to bring it back. **Delete** removes printers for good, with their access codes: it first shows how many and which, and deletes only when you confirm. A printer that is printing is marked: its print goes on, but printfarm no longer follows it. Past jobs stay in the job history.

**Moving printers to another farm:** tick them on the same page, press **Export…**, give a passphrase and press **Export chosen**. The file has their addresses and access codes. On the other farm, import it under **Settings › Backup**. Until you archive them here, both farms connect to them and can send them jobs: archive them as soon as they have moved.

Tick **Read-only** for a printer the app should watch but never send anything to. Some models are always read-only until they have been tested; the page lists them, and [compat-matrix.md](../../../docs/compat-matrix.md) has the details.

### Racks

A rack is a group of printers that stand together. Make racks under **Settings › Racks** with **New rack** at the top, and drag the printers into place from the list of printers not in a rack, which stays beside the racks on a wide screen. The pencil button on a rack changes its name and columns, and deletes it. The Status page then shows the printers the way they stand in the room, and a start rule can apply to one rack.

A rack can have levels, one for each shelf. Level 1 is the bottom shelf, and the page shows it at the bottom, as the rack stands. Drag a printer to the level it stands on and to its place in the row; the others move along, so a level never has gaps. Drop a printer on "New level" to start a shelf above the others. Without a mouse: tap a printer and then tap where it goes, or choose it with Enter and move it with the arrow keys. The level and the place can also be typed on the printer's own page.

On the Status page a rack with levels has one row per level, the top level first. Where a level has fewer printers than the longest one, the rest of the row is shown as empty places. The map draws such a rack from the front in the same way. A rack without levels is laid out by its number of columns, as before. Where the screen is too narrow for that, such as on a phone, the rack gets as many columns as there is room for, as the other racks do: the cards keep one width and one height, a long level goes on over more lines, and each level still begins on a line of its own.

To tell the racks apart at a glance, **Colours** at the top of **Settings › Racks** gives each rack, or each row when rows are on, a colour of its own on Status, on full screen and on the map: a stripe along the rack and a square by its name. The six colours keep clear of the state colours and repeat after the sixth. It is off until you choose it, and the name always stands beside the colour.

#### Rows of racks

When the racks stand in rows in the room, the app can show them that way. Rows are off until an administrator ticks **Rows of racks** under **Settings › Features**; with the box empty, nothing in the app mentions rows.

With rows on, **Settings › Racks** shows the racks row by row, side by side as they stand, and the racks in no row last, each with a list to put it in a row. Make a row with **New row** at the top. On a rack in a row, ← and → move it left or right and × takes it out of the row; ↑ and ↓ beside a row's name move the row, and its pencil button renames or deletes it. A rack stands in one row or in none, and deleting a row does not delete its racks.

What rows change:

- The Status page shows each row with its name, the racks of the row side by side, from left to right. Racks in no row come last, under "Not in a row". On a narrow screen the racks of a row wrap below each other.
- The filter lists the rows before the racks, and Full screen can show chosen rows, or one row at a time.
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
- A warning from a printer that goes on printing, or stands idle, is written in short yellow text under the job; the whole text and the code are in the printer's panel. When five printers or more have the same warning, it is said once above the racks, "30 printers: …", and their tiles show a yellow warning mark in its place.
- The calibration a Bambu Lab printer runs by itself after setup is called "Calibration" on the tile, not by its internal file name.
- XL shows the same in two columns, with the temperature graph of the last 30 minutes beside the job; the temperature line has a stroke in each line's colour. XL also shows when the print started and how long it has run (or how long an idle printer has been free), every AMS with its spools, the speed, the chamber light, the fans and the firmware. The graph appears once the app has a few minutes of temperatures.

Every tile has a stripe on its left side in the state's colour, and on M, L and XL the state is also written in a coloured label before the model: green printing, yellow paused or stopped, red error or failed, violet finished, grey idle; the racks are a darker or greyer plane under the tiles. A printer paused by a person keeps its bar, in yellow, with "Paused" where the end time would be. A printer that stopped for an error shows the error itself in red, for example "Paused: AMS slot 2 is empty", or only its code when the app has no text for it ("error 0300-8000", "warning …" for a warning); rest the pointer on it for the whole text and the code. An idle printer says what it printed last, "Last: benchy", and on L and XL also how it ended, "finished 14:02", "stopped" or "failed", with the plate picture when the app still has it; the line is left out when the app does not know. Right after a print the tile's left edge shows how it ended, green, yellow or red, and the state line adds how long it took, "Finished 14:02 · 3 h 12 min", or how far it came, "Stopped 10:40 · 41%", with the printer's reason under the job when it gave one. A print you stopped on a Bambu Lab printer says "Stopped" in yellow, although the printer itself calls it a failure.

Click a tile to open the printer: temperatures, material, the job, error texts and the buttons for that printer. The panel also has:

- **Files on printer**: the print files on the printer's own storage. **Print** beside one (operators) copies it to the archive and opens it with this printer chosen; the model and nozzle are checked before it is sent, as for any file.
- **Chamber light** and **Speed** (Silent, Standard, Sport, Ludicrous) on Bambu Lab printers. An operator can change them; the speed only while a print runs or is paused. The panel says when the printer has not confirmed the change yet.
- **Running hours**: the hours the app has counted printing. A start value for the hours from before the app is set on the printer's Edit page.

The tile itself has one button for the most likely next step: **Pause**, **Resume**, **Details** (on a printer with an error; it opens the printer and never resumes it), **Start** or **Print**. A printer with a camera has a camera button beside it, on M, L and XL.

The camera picture is a still picture, refreshed every 10 seconds. In the printer's panel, and in the picture the tile's camera icon opens, **Live** switches to live view on Bambu Lab printers: about 5 pictures a second. X1, H2 and P2S printers need the camera add-on for it (**Settings › Add-ons**), and "LAN-only liveview" turned on at the printer. A live view stops by itself after 5 minutes; **Keep watching** starts it again. On a phone, and when you are signed in from outside the local network, the live view comes at no more than 2 pictures a second, and smaller (640 px) when nobody else watches that camera full size, to save the connection. **Open in window** shows one printer's camera in a browser window of its own, with its state and progress on top, which you can move to another screen. The server shows a few cameras live at once (6, or 2 on a Raspberry Pi; an administrator changes it on the camera add-on's row), and each signed-in person 2; past that you get the still picture and a line that says why.

Useful on this page:

- **Filter** and the search field narrow the page down to a model, a rack, a material, a nozzle or a name.
- The bottom line of each tile shows the nozzle and the loaded material, for example "0.4 · PETG"; with an AMS the tray in use, or "AMS" when none is.
- **Select** lets you tick several printers and act on them together. While you select, the row with the search and the filter becomes the action bar: how many you ticked, every action with how many of them it applies to, **All shown** (it ticks every printer the search and filters show; press it again for **None**) and **Done**. An action that applies to none of them is greyed; tap it, or rest the pointer on it, to see why.
- **Tiles** and **Map** are the two views: the tiles, or the racks as they stand in the room. **Map** is there when the floor map is switched on under Settings › Features.
  - An administrator draws the room with **Edit map**: drag the racks into place, and ↻ turns a rack (on a phone this button, and the × that removes a text, is a fingertip wide however small the map is drawn). **+ Text** puts a name on the map, such as "Entrance".
  - **+ Wall** draws walls: drag from one end of a wall to the other, or tap both ends. A wall drawn almost straight is made straight. **+ Pathway** draws an area for a walkway or aisle, dragged from corner to corner, and asks for a name, which may be left empty. **+ Door** puts a door where you tap; near a wall it goes into the wall. Press the button again, or Esc, to stop drawing.
  - Without a tool chosen, tap a wall, pathway or door to choose it: drag it to move it, and drag a round handle to change its length or size. The buttons above the map remove it, and turn a door. On a computer × and ↻ on the map do the same. Nothing is saved until you press **Done**; **Cancel** leaves the map as it was.
  - The walls, pathways and doors lie under the racks, on Status and in the **Floor map** box on full screen.
- **Tile size** goes from S to XL.
- **Full screen** is for a screen on the wall. It shows boards: a board is a grid of boxes, and each box shows one thing.
  - **Full screen** opens a short dialog. Tick the boards this screen shows, put them in order (drag, or ↑ and ↓), choose how many seconds each is shown, and press **Start**. The choice is kept on this screen; the boards are shared by every screen. The first board, **Whole farm**, shows how many printers print, wait and are idle, the clock, and every printer.
  - The boxes: **Printers**, **One printer, large**, **Camera**, **Attention**, **Starting soon**, **Queue**, **Next free printer**, **Finishing soon**, **Latest events**, **Active projects**, **One project**, **Farm figures**, **Statistics**, **Failed today**, **Clock**, **Floor map** and **Message** (a short text only an administrator writes, such as "Lunch at 11:30"). A box for a part of the app that is switched off is not offered.
  - A **Printers** box shows the whole farm, chosen rows or racks, or a filter (state, model, material, nozzle or project), all at once or one row or rack at a time. Its tiles show what can be read across a room; more lines, such as temperatures or the model picture, can be added.
  - Operators and administrators change the boards with **Edit boards**: add a box from the list on the left, drag it into place, and set its width and height. **Edit…** (or a double-click on the box) opens its choices, with a preview that changes as you choose; **Done** keeps them, **Cancel** leaves the box as it was.
  - The button in the top corner fades after a few seconds; move the mouse to see it. Esc, or **Exit full screen**, leaves it.

## 4. Print a file

### Put the file in the archive

Open **Files** and choose **Upload** at the top right, or drop a file anywhere on the page. The app takes sliced files (`.gcode.3mf` from Bambu Studio or OrcaSlicer, `.bgcode` and `.gcode` from PrusaSlicer). It reads which printer model, nozzle and material the file was made for, and shows that next to the file. The files are shown as a grid of cards or as a list; in the grid, the buttons S, M and L beside **Grid** set the size of the cards, as the tile size on Status. S fits more cards on the screen and keeps every line, M is the usual card and L has larger pictures (not on a phone, where M already fills the width). Each device remembers its choice.

Where the full OrcaSlicer runs beside printfarm, **Open OrcaSlicer** is at the top of the page. In OrcaSlicer the archive is the folder `printfarm › archive`: open files from there. Save in `printfarm` or in one of the archive's folders, and the file shows up here a few seconds later, marked "From OrcaSlicer".

**Filter** next to the search field narrows the archive down to a model, a material, a nozzle or a print time, and holds the sort: choose, then press **Apply**. The button shows how many filters are on. A file stays in the archive and can be printed as many times as you like. Folders keep the archive tidy. A deleted file goes to the trash and can be restored until the trash is emptied.

### Straight from OrcaSlicer on your PC

When an administrator has switched on **Slicer link** (Settings › Features), OrcaSlicer on a PC on the local network can send to printfarm as to a print server:

1. Open **Settings › Slicer link** and press **Make a key**. The key stays the same, and stays on that page, until someone presses **Revoke the key**. With login off, everyone who uses printfarm shares the one key.
   The same page offers **Ready profiles for OrcaSlicer**: download one, or all of them, and open it in OrcaSlicer with File › Import › Import Configs. The printer "printfarm P1S 0.4 nozzle" is then in OrcaSlicer's printer list with the address and your key in it, and you can skip step 2. A profile file holds the key: give it only to those who may send to the farm.
2. To set it up by hand instead: in OrcaSlicer, press the connection button beside the printer's name. Choose host type "Octo/Klipper" (only the name of OrcaSlicer's connection type: printfarm does not run Klipper printers), paste the address for the printer's model from the page, and paste the key as the API key. Press "Test". For a Bambu printer, first tick "Use 3rd-party print host" in the printer settings and save that as a preset of its own.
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

**Slots** (a file with several filaments on a P1S, P2S, H2S or a printer with two extruders, and every file on a printer with two extruders: the H2C, and the H2D, H2D Pro and X2D, which are assumed): when you tick printers, the dialog shows a table for each one, with each filament in the file and the slot it will print from, matched on material and colour. A slot with another colour, an unknown colour or no match is marked with the reason; choose the slot for it in the list before you press **Print**. The app never picks an empty slot. Other printers, files with one filament (except on a printer with two extruders), and **Any free printer** have no table: the app picks the feeder by itself.

Only printers the file fits are shown. A file made for another model or nozzle is not sent to the wrong printer.

You can also start from the printer: open its tile and choose "Print on this printer".

### When the app asks "Are you sure the printer is ready?"

The app asks before it sends when something suggests the printer is not ready. The usual reason is that the last print finished and the part may still be on the plate. Others are an error code on the printer, a last print that stopped early, or material that does not match.

Go and look at the printer. Then choose **Send anyway**, or **Back**.

### The door says the plate is cleared

On an H2S or P2S the app can see the door. With "The door means the plate is cleared" on, opening the door after a finished print, taking the part off and closing it tells the app the plate is empty: the tile says "Cleared by the door 14:02", and the app no longer asks whether the part has been removed. The door must be open for at least 5 seconds. For 30 seconds the tile has **Undo**, in case you only looked.

It is off until you turn it on: for a whole printer type under **Settings › Start rules**, or for one printer in its settings, which can also turn it off for that printer alone. The printer itself does not check that the plate is empty, so a door opened and closed with the part still inside starts the next print onto it. If the printer shows another finished print than the one the door cleared (it printed while the app was away), the app asks about the part again.

**A printer with two extruders (the H2C, and the H2D, H2D Pro and X2D, which are assumed).** A file sliced for the printer in Bambu Studio says which extruder prints each filament. The app feeds each filament from its own side: the left external spool or an AMS on the left for the left extruder, the right external spool or an AMS on the right for the right one. When the material is loaded only on the other side, the print does not start, and the app says which filament and where it is loaded. The nozzle is checked for each side; on an H2C a nozzle in the rack counts on the right, because the printer swaps it by itself. A file sliced for one nozzle cannot be started on a printer with two extruders: slice it for that printer in Bambu Studio. See [features/two-extruders.md](../../../docs/features/two-extruders.md).

### Files that do not fit

When automatic slicing is set up, the app can slice a model (STL or a 3MF project) for the printer it is going to, and "Slice for …" makes a version for another model or nozzle. The slice form has the same **Print quality** and **Adjust**; with nothing chosen, each model uses its default from Settings › Slicing. Without it, slice the file yourself and upload the result. See [features/slicing.md](../../../docs/features/slicing.md).

When Settings › Slicing says the slicer is too old (a farm set up with Docker before 1.0.12), Standard still slices, but Strong, Fast, Fine detail where it adds thinner layers, and Adjust fail until the slicer is moved. In `compose.yaml`, change the slicer's line `image: printfarm-slicer:<version>` to `image: ghcr.io/graabror/printfarm-slicer:1.0.13` and remove `pull_policy: never` under it. Then, with internet: `docker compose --profile slicer pull` and `docker compose --profile slicer up -d`. Without internet (the release download has no slicer file): `docker pull --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:1.0.13` (`linux/arm64` for an arm64 farm such as a Raspberry Pi: the farm's architecture, not that machine's) and `docker save` on a machine with internet, and `docker load` on the farm; then put the OrcaSlicer AppImage named in `slicer.lock` in `./slicer-data`, and start the slicer as above. The update itself never changes the slicer.

Every place in the app that takes a file also takes files dragged onto it.

## 5. Follow the jobs

**Jobs** has four tabs:

- **Waiting**: files that are sent and have not started yet. The queue keeps trying until they start. An operator can move them up or down, or cancel them. A send that has waited one hour for its printer (no contact, or the wrong material loaded) is cancelled by the app, so it cannot start long after anyone looked at the plate. The file stays under Files: send it again when the printer is ready.
- **Active**: what is being transferred or printed now.
- **Finished**: what has ended, and how.
- **Hidden**: finished jobs that are put away. Finished jobs older than 7 days are hidden every night by themselves, and **Clean up** on Finished hides older ones at once. **Show again** brings a hidden job back. An administrator can delete hidden jobs for good under **Delete hidden jobs** on this tab; the files stay in the archive and Statistics keeps its counts, but the log loses those jobs' events.

A send can wait for an ordinary reason. The line says which: the printer is still printing, the file is being transferred, or a start rule holds it back for a few minutes so that not all printers heat up at once. When it waits for its power circuit, the printer is also listed under Attention, so you can see which fuse is full.

To stop a print, open the printer and choose **Cancel print**. A cancelled print cannot be resumed.

**Starts on several printers waiting for a person.** A send to several printers made the older way, where the file was transferred without starting, has a page of its own: the file, and one line per printer with its state, its place in the start queue or why it cannot start now, and a link to the job. Everyone who is logged in can open it. An operator ticks **Printers that are ready** and presses the start button, with a **Staggered start** (printers per round and minutes between rounds) in place of the start rules' batch rule; rack and heating rules still apply. **Cancel starts not sent** removes the starts not yet sent; running prints go on. The print dialog no longer makes such sends, so this page is only reached from the address of one that exists.

**Statistics.** While Statistics is on (**Settings › Features**), the **Statistics** page in the menu shows how the farm has printed in a period: **Today**, **7 days** (the default), **30 days**, **This month** or **Custom…**, which has Yesterday, This week, Last week, Last month, This year, the last N days and a calendar; ‹ and › step to the period before or after. The figures are prints, success rate, utilization and cancelled, each compared with the period before, and **Objects printed**: the objects in finished prints, counted from the file, with those lost in failed and cancelled prints under it. Below are a graph of the prints, the figures **By model**, **Problem printers**, **Utilization by printer**, **By file**, and **Error types**: the error codes in categories such as Filament and feeding, AMS or Motion, each a fold with its count and printers, and last **Routine: loading and changing filament (not faults)**, folded. Prints started outside the app count too. How long statistics are kept is set under **Settings › Statistics**.

**Quality records.** Not finished yet (see [Features you can switch off](#features-you-can-switch-off)). When an administrator has switched on **Quality records** (Settings › Features), the print dialog has a check box **Quality record (qualify this file)**. It is empty each time the dialog opens. Under it the dialog says whether the file is qualified for each printer type that fits.

Tick it for a new or changed file. The printer is then sampled every 10 seconds for the whole print, the camera takes a picture at the end where the printer has one, and an exact copy of the file goes into a folder of its own. The printer's tile says **Quality record** on its bottom line while it records (the larger tile sizes).

When the print has ended, **Attention** lists it under **Quality records**. Open it, look at the part, and choose **Approved**, **Rejected** or **Failed** (Rejected and Failed need a defect or a note). Press **Save inspection and make the report**: the report, with the temperature graph and the photo inside it, is stored in the folder. **Open report** shows it; print it or save it as PDF from the browser. **Export** lets you tick what goes in before you hand it out (the serial number is left out unless you tick it), and gives operators the folder as a zip, for a USB stick.

An Approved record makes the file **Qualified**: Files shows a badge, and **Qualified files** lists every qualified file with its printer type, nozzle, material and plate. A file that is sliced again is a new file and needs a new record. How it works in detail: [features/quality-records.md](../../../docs/features/quality-records.md).

## 6. When something needs a person

The menu shows a number next to **Attention** when a printer waits for you. The page groups the printers by reason, and each card says what to do. **Open the printer** on a card shows that printer's panel on Status. Under **Projects** each card names the project (or the printer), says in a few words what is wrong, and has the button that fixes it: **Add a file**, **Set verdicts** or **Show the printer**. The list updates by itself. Press a group's heading to fold it; its count stays in view. A large group of printers with no contact starts folded. Each device remembers which groups you folded, and a folded group stays folded when new printers come into it.

### A printer is held

The app *holds* a printer when it cannot be sure the next print is safe to start. For example: the last job failed or was cancelled, the printer refused a start, a start stopped right away, or the outcome is unknown. A held printer starts nothing, and its waiting sends stay in the queue.

1. Go to the printer. Read the reason on the tile or under Attention.
2. Clear the plate and fix what was wrong.
3. Choose **Release**. With the door signal on, opening the door for the plate and closing it again releases a printer held after a failed, cancelled or stopped job, 30 seconds after the door closes. The queue goes on when the printer is ready. **Force start** starts the next waiting job now, past the start rules, but not past a full power circuit: then the button is gone and the page names the circuit. It counts for that one start: if the start fails, the next attempt follows the start rules again. Use it only when you stand by the printer.

### A file is on the printer but did not start

When a transfer failed, or the printer refused the start, the job stays under Jobs with the reason. Open the job. "Transfer to printer" copies the file again without starting, and "Start print" starts it when you have checked the printer. The tile shows **Start** for the same job.

### Start unclear

The app sent a start and lost the answer. It does not send again, because that could start a second print on top of the first. It compares with what the printer reports, and when that does not settle it, it asks you. Look at the printer and follow the text on the tile.

### No connection or Access rejected

- **No connection:** is the printer on, and on the network? Has its address changed? Correct the address under Settings › Printers.
- **Access rejected:** the access code or password has changed on the printer. Enter the new one under Settings › Printers.
- **Certificate changed** (Bambu Lab): the printer shows another certificate than when it was registered, and the app does not connect. This happens after a firmware update or a reset. When you know the reason, an operator or an administrator chooses **Accept new certificate** under Attention or on the printer's **Edit** page; it asks once more, and the log says who.

### An error on the printer

The tile shows the error's text, or its code when the app has no text for it: "warning 0500-0600-0002-0070" in yellow for a warning, "error …" in red for an error. When Bambu gives no text for a code, the tile may say what the codes next to it on the same printer model are about, "warning: probably the camera"; that is a hint, not Bambu's text. **Details** opens the printer with the whole text and the code. Texts for Bambu Lab printers are added under **Settings › Error codes**. That page also lists the codes on your printers that have no text; choose one to write your own, and the printers show it from then on. Your own text is for the language you are using, English too, and works whether or not **Texts** is switched on.

### Maintenance

Select a printer and choose "Set to maintenance" to take it out of use. The queue leaves it alone until you choose "Maintenance done".

## 7. Projects

A project is one order: one or more parts, each with a **Target count** ("400 brackets"). Switch it on under **Settings › Features**; then **Projects** is in the menu. The design, with every rule, is in [features/projects.md](../../../docs/features/projects.md).

The **Projects** page opens with a card for each active project: how many parts are Accepted, in progress and Rejected, when it is done about, the pace, how many of its printers print (with a chip per printer showing its percent, or that its plate needs clearing), and **Needs a person** with the button that fixes each thing: **Accepted** or **Rejected** for a plate, **Add a file**, **Set verdicts**, **Try again** or **Choose printers**. The cards update by themselves. Drafts, paused and finished projects, and the **Shared printers**, are folded below; open Shared printers to see which project each of them prints for now, how far it has come and when it is done.

1. **New project:** press **+ New project**, and give a name, a reference (an order number) and a priority: High, Medium or Low. It starts as a draft.
2. **Parts:** add each part with its target count. Then drag files onto the part, one or several at once: a source file (STL or 3MF) is sliced for every printer type the project uses, with the material you choose, and a 3MF project keeps its own settings for the same printer brand; a finished sliced file is used for its own printer type. Check **Parts per plate** and the settings in the table, and press **Approve** (or **Approve all alike**). Automatic slicing needs the source file: finished G-code only fits the printer type it was sliced for. To say how the part should come out, open **Print quality** on the part and choose **Standard**, **Fine detail**, **Strong** or **Fast**: the app picks each printer type's own profile for it and shows which. **Adjust** sets your own layer height, walls, infill, supports and brim on top, and **Advanced** chooses an exact profile for one printer type. The files are kept in the file archive in the **Projects** folder, under `<reference>/<part>`. The app keeps that folder, so it cannot be renamed.
3. **Printers:** on the **Printers** tab, press **Choose printers…**. Tick rows, racks or single printers in the tree (filter by model, nozzle or name), and see what is chosen on the right. **Own printers** of the project are used by it alone; **Shared printers (all projects)** are shared by every active project, the highest priority first. A whole rack or row also takes printers added to it later. **Choose on Status** lets you tick printers on the Status page instead and bring them back. Press **Save**.
4. **Activate.** If a project with a lower priority has started, you choose: **Jump ahead**, or let it finish first.

A project opens on **Overview**. At the top a bar shows Accepted, in progress and left of the target, with the parts on Rejected plates beside it (they do not count), and when the project can be finished at the earliest. Under it, **Waiting to be cleared** lists the project's printers with a finished plate, with **Accepted** and **Rejected** on each and **Select all** to clear several at once, and **Printers in the project** lists every printer that works for it: what it does, the part and file, and how far the print has come and when it is done. Printers that need a person come first. The lists update by themselves. Further down: the pace, the share Rejected, what else needs a person, and filament and printer hours so far. **Active projects**, a box on **Full screen**, shows one project at a time in large type, a new one every few seconds, with what needs a person in yellow. The other tabs hold the parts and files, the printers and the plates.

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

**Stock** has two tabs, **Filament** and **Parts and supplies**. Add what you have with "+ Add…": choose the **Kind** (Filament, Printer part, Consumable, Tool or equipment, or type your own), the part's name, where it is and how many there are. Only the name and the kind are needed; supplier, the supplier's part number, price per piece, "Warn when fewer than" and "Order up to" can wait. The fields with a list (kind, type, unit, supplier, manufacturer, material, where) suggest what you have used before, the most used first, and narrow as you type; if nothing fits, choose "+ Use «…» as new" and it is offered next time. Below the warn level an item is marked **Low**, and shows in **Attention**. A long list shows 200 lines at a time; search or filter to find an item, or press "Show 200 more" under the list. To clear out several rows at once, tick them ("Select all rows shown" above the list ticks every row on the page) and press **Remove selected…**: what is still in them is taken out and logged, and the removal can be undone under History.

The ⋯ button holds **History**, **Print labels** (a sheet with a QR code per item that opens the item on a phone; A4 or a label printer; the address in the codes is the same as on the printer labels), **Download CSV**, **Import** (a CSV file with the same columns; you see "12 new, 30 changed" before anything is saved, and the import can be undone in History) and **Stock settings** (locations and shelves, the lists in the form, labels, warnings, and counting mode). With counting mode on, a **Count** button lets you choose a shelf or everything, type what you find or scan a label, and see the differences before saving. More in [features/stock.md](../../../docs/features/stock.md).

## 9. Keeping printfarm running

Most of these are for the administrator. Each is one page under Settings, where the pages stand in groups by what you come to do: **Printers and power** (printers, racks, error codes, power, power circuits, firmware), **Production** (start rules, stock settings, slicing with slicer link under it, quality records), **People and access** (users, remote access) and **Administration** (features, add-ons, statistics, notifications, texts, history, backup, update, log, feedback, about and setup). A page that belongs to a feature is there only while the feature is on, in the same group as on the Features page; Statistics stands under Administration. **General**, at the top, is for the device you are using. To find a setting by name, type a word in **Search settings** above the menu: it lists the pages that have it.

A page in several sections, such as Slicing, lists its sections under its name in the menu: a click jumps to one, and the one you are reading is marked. Each section folds with the arrow before its heading.

| Page | What you do there |
|---|---|
| **Backup** | A backup of the settings and the history is made every night at 03:00, and the last 14 are kept. The files in the archive are in a weekly backup on Sundays, and the last 2 of those are kept. The automatic backups do not hold the key to the access codes, since it is on the same machine; make one with a passphrase for that. "Back up now" makes one at once. Download a backup now and then and keep it somewhere else: a backup on the same machine does not help when the disk fails. **Delete** beside a backup asks first, and says so when it is the newest one or has the key; **Delete older backups** takes a number of days or a date, shows which would go and how much space that frees, and keeps the newest backup, and those with the key unless you tick them too. Each deletion is written to the log |
| **History** | How many days the app keeps old history: the events of ended jobs (365), who did what (730; 90, 365, 730 days or for ever), sends to many printers (365) and stock movements (730); 0 keeps it for ever. Older entries are deleted every night at 03:30, after the backup. Jobs themselves are kept until an administrator deletes hidden jobs (the **Hidden** tab under Jobs) |
| **Update** | Upload an update file, or put it on a USB stick. **Look for new versions** is off until you choose Stable or Beta: the app then asks GitHub once a day, tells you when a version is available and lets you download it. Update files that are no longer newer than the running version are removed automatically. The app checks the file's signature and installs nothing until you press **Install**. It makes a backup first. Prints in progress continue; the Status page is away for up to two minutes. On a Mac or a Windows PC with Docker Desktop this needs the small update helper the installer sets up (1.0.27 or newer). See [operations/update.md](../../../docs/operations/update.md) |
| **Features** | Parts of the app you can switch on or off, listed below. A feature that is on and has settings gets its own page in the menu, in the group where its task belongs |
| **Stock settings** | Locations and shelves (grouped in areas), the kinds, types, units and suppliers offered in the stock form (rename, merge or remove them), the label format, import and export, the low-stock warning in Attention and Notifications, and counting mode (off). Operators and administrators |
| **Add-ons** | What can be installed beside printfarm (automatic slicing, the full OrcaSlicer in the browser, and the camera add-on for live view on X1, H2 and P2S printers, with how many cameras may be live at once): what it gives, its size, what is fetched and from where, and whether it is installed. To add one, it gives the line to paste in a terminal on the printfarm machine, or the way with a USB stick; the app itself installs nothing |
| **Start rules** | How printers start, in plain words: "Start at most 3 printers, then wait 2 minutes", with a sentence that reads the numbers back for your farm ("30 printers take about 18 minutes to get going"). Each rack can have its own, stricter limit, simulated racks too, and you can limit how many printers heat at once. With **Power circuits** on (not finished yet), a bar shows the load on each fuse now; while the Features page does not offer them, Start rules does not mention them. Also how long a send may wait for its printer before it is cancelled (60 minutes; 0 means never), and for which printer types the door means the plate is cleared (off; the door must be open 5 seconds) |
| **Power circuits** | The fuses the racks are on (10, 16 or 20 A) and how much each printer model draws while it heats up. A start waits when the printers heating on its fuse, plus the new one, would go over 80 % of the fuse; the tile and Attention say so, and name any printer without contact, which counts as heating until it answers. A printer in maintenance counts as nothing. Not finished: only while it is on under Features (see Features you can switch off) |
| **Notifications** | Messages to a receiver inside the local network when a print finishes or a printer needs attention: your own receiver, and for an administrator the shared one, on one page. Nothing is sent until a receiver is filled in. Operators and administrators |
| **Statistics** | How long statistics are kept (90 days to begin with; older ones are deleted every night after the backup), and **Show what would be deleted**, which says how many prints go before anything is deleted. Only while Statistics is on |
| **Users** | People and their roles: add, change the role, disable or delete someone, and set a new password for someone who has forgotten theirs |
| **Remote access** | Who gets in: access from outside the local network, on or off, and whether the local network needs a login. Below it, who has logged in from there: summed up for 7 days, 30 days or all, refused first, one line per user, and **Download CSV**. **Keep remote sign-ins for** chooses how long that list goes back: 30, 90 (recommended), 365 or 730 days. A warning says when a proxy or CDN hides the visitors' addresses |
| **Firmware** | Which firmware the printers run and which version you have approved. Not finished: only while it is on under Features (see Features you can switch off) |
| **Power** | Relays that switch the power to a printer or a rack. Off until you switch it on under Features |
| **Slicing** | The slicer service, and per printer type (model and nozzle) the default print quality, which filament profile slices each material ("PETG → Bambu PETG Basic"; the material itself comes from the print or the loaded filament) and the process profile; **Filament per material** is folded until you open it, and **Save the printer types** saves the cards above it. Also OrcaSlicer in the browser |
| **Quality records** | How often a record samples the printer, how long it waits before the end photo, the temperature band, the report language, the site name on the report, whether the full serial number is stored, and what is ticked when a report is exported. Not finished: only while it is on under Features (see Features you can switch off) |
| **Slicer link** | Your key and the addresses for sending files straight from OrcaSlicer on your PC. Off until it is switched on under Features |
| **Texts** | Change any text in the app, per language, English too. It opens in the language you are using; choose another in the list. Each row shows the English text, with its key below it. Your changes survive updates. Off until it is switched on under Features |
| **Log** | Printer errors, state changes, job events and app errors, newest first. Filter by level (all, warnings and errors, errors only), by source (printer, job, app) and by printer. Everyone who is logged in can read it |
| **Feedback** | Notes and error reports written with the Feedback button |
| **About and setup** | The version and the licence, and **Run the setup wizard again**: it asks first, and what you have set up is kept |

### Features you can switch off

**Settings › Features** lists the parts of the app that not every farm needs, in four groups: **Production**, **Status and display**, **Printers and power** and **Administration**. Tick the ones you use and press **Save the features**. A part that is off is hidden: it is out of the menus, and its pages cannot be opened. Nothing it has stored is deleted, so it is all there again when you tick the box. **Statistics is the exception:** switching it off deletes every statistic, so the app asks first and says how many prints go; while it is off nothing is collected.

A new installation starts with only the camera on the tiles, and Slicing when the installation has a slicer. An installation updated from an earlier version keeps what it had on.

| Group | Feature | When it is off | To begin with |
|---|---|---|---|
| Production | **Stock** | The Stock page is out of the menu | Off |
| Production | **Slicing** | The Slicing page, the slicing part of a file's page and the link to OrcaSlicer are gone. Files that are already sliced print as before; a file that must be sliced for a printer cannot be sent to it. Needs the slicer add-on: switched on without one, the page says how to add it (Settings › Add-ons) | On when there is a slicer |
| Production | **Projects** | The Projects page is out of the menu, and printers pull no plates. Projects that were active are kept as they are | Off |
| Production | **Slicer link** | OrcaSlicer on a PC cannot send files to the app, and "Open in OrcaSlicer" is gone. Keys that are made are kept | Off |
| Status and display | **Camera on the tiles** | The camera button on the tiles is gone; the camera is still in the printer's panel | On |
| Status and display | **Floor map** | The Map view on Status is gone. The map that was drawn is kept | Off |
| Status and display | **Rows of racks** | Racks are shown one by one, and nothing mentions rows | Off |
| Status and display | **Statistics** | The Statistics page and its settings are gone, nothing is collected, and the statistics are deleted when you switch it off (after a question). Switched on again, it counts from then | Off |
| Printers and power | **Power relays** | The Power page is out of Settings. A relay that is set up keeps its settings | Off |
| Administration | **Texts** | Settings › Texts is gone. Your changes to texts stay in use | Off |
| Administration | **Feedback button** | The Feedback button at the top of every page is gone. The list of reports under Settings stays | Off |

**Not finished yet:** Quality records (Production), Power circuits and Firmware (Printers and power). The page and the setup wizard offer them only on a farm that already has them on, so they can be switched off; once off, they are no longer listed. A tester can list them with `PRINTFARM_PREVIEW` in `printfarm.env` ([configuration.md](../../../docs/operations/configuration.md)); they then carry a **Preview** mark.

| Group | Feature | When it is off | To begin with |
|---|---|---|---|
| Production | **Quality records** | The check box in the print dialog, the Quality records page and Qualified files are gone, and nothing is recorded. A record that is running finishes. Records that exist are kept | Off |
| Printers and power | **Power circuits** | Starts are not held back by fuses, and the Power circuits page is out of Settings. Circuits that are set up are kept | Off |
| Printers and power | **Firmware** | The Firmware page is out of Settings | Off |

Sign-in, roles, the log, backup, update, remote access, the start rules and the questions the app asks before a start are not features, and cannot be switched off.

### Moving to a new machine

**Settings › Backup** restores a backup on the new machine. With the simple installation, the USB installer also offers to restore a backup it finds on the stick. Use a passphrase when you make a backup you carry around: it then includes the key that opens the printers' access codes, encrypted.

### Reporting a problem

The **Feedback** button is at the top of every page while an administrator has it on under **Settings › Features** (a new installation starts with it off). Write what you did and what happened. The app attaches the page, the version, the printers on the page and the latest errors from the log. It never attaches addresses, serial numbers or access codes.

printfarm sends nothing by itself. Reports stay on the printfarm machine until an administrator exports them under **Settings › Feedback** as a ZIP file. When the machine has no internet, carry the file on a USB stick to one that has, and attach it to an issue at <https://github.com/graabror/printfarm/issues>.

The list has three tabs: **New**, **Done** and **All**. An administrator's export marks a report done, and so does **Mark as done**. A user's own download under **My feedback** is only a copy for that user: the reports stay new for the administrator. A report that was exported is deleted from the app a number of days after the export (30 unless an administrator sets another number on the page); one opened again, or never exported, stays.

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
