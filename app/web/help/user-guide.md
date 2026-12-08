# User guide

This guide takes you from a newly installed printfarm to daily work with it. It follows the order you meet things in: get in, add the printers, print, and deal with what goes wrong. You do not need to know Linux or networks to follow it.

Words the app uses in a particular way, such as *send*, *transfer* and *hold*, are explained in the [glossary](../../../docs/glossary.md).

| You want to | Read |
|---|---|
| Install printfarm | One line per way: [on Linux with internet](../../../docs/operations/install-linux.md), [with Docker Compose](../../../docs/operations/install-docker.md) or [from a USB stick](../../../docs/operations/install-usb.md) |
| Use the app | this guide |
| Change how the program runs (ports, login, proxy, slicer) | [operations/configuration.md](../../../docs/operations/configuration.md) |
| Know exactly how a function behaves | the documents in [features/](../../../docs/features/) |

> **Safety.** A 3D printer that prints without anyone watching is a fire hazard. printfarm shows what the printers report, and it can be wrong or late. It is not a safety device.

## 1. Open the app

Open a browser on any device on the same network as the printfarm machine and go to its address. After a USB installation that is `http://printfarm.local`. Otherwise it is `http://<the machine's address>:8000`.

The menu has eight entries:

| Entry | What it is for |
|---|---|
| **Status** | Every printer as a tile, placed in its rack. This is the page you keep open |
| **Attention** | The printers that wait for a person, with the reason |
| **Files** | The file archive: upload, sort and print |
| **Jobs** | What is waiting, what is printing and what has finished |
| **Stock** | Filament and spare parts |
| **Statistics** | How much the farm has printed |
| **Help** | This guide, inside the app. It needs no internet, and it opens at the part about the page you are on |
| **Settings** | Everything you set up once |

### Who can do what

Whoever installed printfarm chose who must log in: nobody, only people outside the local network, or everybody. When nobody logs in, every device on the network works as an operator.

| Role | Can |
|---|---|
| **Viewer** | See status |
| **Operator** | Also send files to printers, control prints, keep the stock and change a printer's settings |
| **Administrator** | Also add and delete printers and users and change the app's settings |

An administrator adds people under **Settings › Users**, and sets a new password there for someone who has forgotten theirs. The first administrator is made during installation. If that was skipped, or the only administrator's password is lost, run one of these on the printfarm machine:

```bash
sudo printfarm create-admin
```

```bash
sudo printfarm reset-password --username admin
```

Both ask for the new password, which must have at least 10 characters. With Docker, the same commands are run in the folder with `compose.yaml` as `docker compose exec printfarm printfarm create-admin`.

### Language and theme

**Settings › General** has the language (English, Norwegian or Ukrainian) and a light or dark theme. Both are saved on the device you are using, so the TV on the wall and your phone can differ.

Where people read different languages, an administrator can put a language switch at the top of every page: under **Language** on the same page, tick the languages under **Language switch on every page** and save. The page then says that the switch is on and which languages it offers. Everyone then changes language with one click, on their own device. It is off until two or more languages are ticked.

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

**A printer you no longer use:** press **Archive**. The app stops connecting to it and it leaves Status, but its jobs and statistics are kept. Archived printers are in their own part at the bottom of the page; **Restore** brings one back. **Delete** removes it for good, with its access code.

**Moving printers to another farm:** tick them on the same page, give a passphrase and press **Export chosen**. The file has their addresses and access codes. On the other farm, import it under **Settings › Backup**. Until you archive them here, both farms connect to them and can send them jobs: archive them as soon as they have moved.

Tick **Read-only** for a printer the app should watch but never send anything to. Some models are always read-only until they have been tested; the page lists them, and [compat-matrix.md](../../../docs/compat-matrix.md) has the details.

### Racks

A rack is a group of printers that stand together. Make racks under **Settings › Racks** and drag the printers into place. The Status page then shows the printers the way they stand in the room, and a start rule can apply to one rack.

A rack can have levels, one for each shelf. Level 1 is the bottom shelf, and the page shows it at the bottom, as the rack stands. Drag a printer to the level it stands on and to its place in the row; the others move along, so a level never has gaps. Drop a printer on "New level" to start a shelf above the others. Without a mouse: tap a printer and then tap where it goes, or choose it with Enter and move it with the arrow keys. The level and the place can also be typed on the printer's own page.

On the Status page a rack with levels has one row per level, the top level first. Where a level has fewer printers than the longest one, the rest of the row is shown as empty places. The map draws such a rack from the front in the same way. A rack without levels is laid out by its number of columns, as before.

#### Rows of racks

When the racks stand in rows in the room, the app can show them that way. Rows are off until an administrator ticks **Rows of racks** under **Settings › Features**; with the box empty, nothing in the app mentions rows.

With rows on, **Settings › Racks** has a part called Rows. Make a row, give it a name, and put racks in it. The arrows move a rack left or right in its row, and a row up or down. A rack stands in one row or in none, and deleting a row does not delete its racks.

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

A value the printer has not reported is shown as **unknown**. The app never guesses. A value that is old is dimmed.

Click a tile to open the printer: temperatures, material, the job, error texts and the buttons for that printer. The tile itself has one button for the most likely next step: **Pause**, **Resume**, **Show cause**, **Start …** or **Print**.

Useful on this page:

- **Filter** and the search field narrow the page down to a model, a rack or a name.
- **Select** lets you tick several printers and pause, resume, release or set them to maintenance together.
- **Full screen** fills a screen on the wall: everything at once, one rack at a time, or a map of the room. What does not fill the screen stands in the middle of it.
- **Tile size** goes from S to XL.

## 4. Print a file

### Put the file in the archive

Open **Files** and choose **Upload**. The app takes sliced files (`.gcode.3mf` from Bambu Studio or OrcaSlicer, `.bgcode` and `.gcode` from PrusaSlicer). It reads which printer model, nozzle and material the file was made for, and shows that next to the file.

Where the full OrcaSlicer runs beside printfarm, **Open OrcaSlicer** is at the top of the page. In OrcaSlicer the archive is the folder `printfarm › archive`: open files from there. Save in `printfarm` or in one of the archive's folders, and the file shows up here a few seconds later, marked "From OrcaSlicer".

A file stays in the archive and can be printed as many times as you like. Folders keep the archive tidy. A deleted file goes to the trash and can be restored until the trash is emptied.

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
   - **Any free printer**: the app picks the first idle printer the file fits.
   - **Specific printers**: tick one or more. Each gets its own copy. The box beside a rack's name ticks every printer in that rack that can take the job now.
3. Press **Print**.

Only printers the file fits are shown. A file made for another model or nozzle is not sent to the wrong printer.

You can also start from the printer: open its tile and choose "Print on this …".

### When the app asks "Are you sure the printer is ready?"

The app asks before it sends when something suggests the printer is not ready. The usual reason is that the last print finished and the part may still be on the plate. Others are an error code on the printer, a last print that stopped early, or material that does not match.

Go and look at the printer. Then choose **Send anyway**, or **Back**.

### Files that do not fit

When automatic slicing is set up, the app can slice a model (STL or a 3MF project) for the printer it is going to, and "Slice for …" makes a version for another model or nozzle. Without it, slice the file yourself and upload the result. See [features/slicing.md](../../../docs/features/slicing.md).

## 5. Follow the jobs

**Jobs** has four tabs:

- **Waiting**: files that are sent and have not started yet. The queue keeps trying until they start. An operator can move them up or down, or cancel them. A send that has waited one hour for its printer (no contact, or the wrong material loaded) is cancelled by the app, so it cannot start long after anyone looked at the plate. The file stays under Files: send it again when the printer is ready.
- **Active**: what is being transferred or printed now.
- **Finished**: what has ended, and how.
- **Hidden**: finished jobs you have put away.

A send can wait for an ordinary reason. The line says which: the printer is still printing, the file is being transferred, or a start rule holds it back for a few minutes so that not all printers heat up at once.

To stop a print, open the printer and choose **Cancel print**. A cancelled print cannot be resumed.

## 6. When something needs a person

The menu shows a number next to **Attention** when a printer waits for you. The page groups the printers by reason, and each line says what to do.

### A printer is held

The app *holds* a printer when it cannot be sure the next print is safe to start. For example: the last job failed or was cancelled, the printer refused a start, a start stopped right away, or the outcome is unknown. A held printer starts nothing, and its waiting sends stay in the queue.

1. Go to the printer. Read the reason on the tile or under Attention.
2. Clear the plate and fix what was wrong.
3. Choose **Release**. The queue goes on when the printer is ready. **Force start** starts the next waiting job now, past the start rules. Use it only when you stand by the printer.

### A file is on the printer but did not start

When a transfer failed, or the printer refused the start, the job stays under Jobs with the reason. Open the job. "Transfer to printer" copies the file again without starting, and "Start print" starts it when you have checked the printer. The tile shows **Start …** for the same job.

### Start unclear

The app sent a start and lost the answer. It does not send again, because that could start a second print on top of the first. It compares with what the printer reports, and when that does not settle it, it asks you. Look at the printer and follow the text on the tile.

### No connection or Access rejected

- **No connection:** is the printer on, and on the network? Has its address changed? Correct the address under Settings › Printers.
- **Access rejected:** the access code or password has changed on the printer. Enter the new one under Settings › Printers.
- **Certificate changed** (Bambu Lab): the printer shows another certificate than when it was registered, and the app does not connect. This happens after a firmware update or a reset. When you know the reason, an administrator chooses "Accept new certificate" under Settings › Printers.

### An error on the printer

The tile shows the printer's error code, and the text for it when the app has one. **Show cause** opens the explanation. Texts for Bambu Lab printers are added under **Settings › Error codes**.

### Maintenance

Select a printer and choose "Set to maintenance" to take it out of use. The queue leaves it alone until you choose "Maintenance done".

## 7. Stock

**Stock** has two tabs, **Filament** and **Spare parts**. Add what you have with "+ Add", with a location and a number. Set "Warn below" and the list marks an item **Low** when it runs down. How the stock follows what the printers use is described in [features/stock.md](../../../docs/features/stock.md). A long list shows 200 lines at a time; search or filter to find an item, or press "Show 200 more" under the list.

## 8. Keeping printfarm running

These are for the administrator. Each is one page under Settings, where the pages stand in groups: **Farm** (printers, racks, start rules, error codes, power, firmware), **Slicing**, **Access** (users, remote access, notifications) and **System** (features, update, backup, texts, log, feedback, about). **General**, at the top, is for the device you are using.

| Page | What you do there |
|---|---|
| **Backup** | A backup is made every night at 03:00, and the last 14 are kept. "Back up now" makes one at once. Download a backup now and then and keep it somewhere else: a backup on the same machine does not help when the disk fails |
| **Update** | Upload an update file, or put it on a USB stick. **Look for new versions** is off until you choose Stable or Beta: the app then asks GitHub once a day, tells you when a version is available and lets you download it. Update files that are no longer newer than the running version are removed automatically. The app checks the file's signature and installs nothing until you press **Install**. It makes a backup first. Prints in progress continue; the Status page is away for up to two minutes. See [operations/update.md](../../../docs/operations/update.md) |
| **Features** | Parts of the app you can switch on or off, listed below |
| **Start rules** | How many printers may start or heat up at the same time, for the whole farm and per rack. Use it when many printers share a power circuit. Also how long a send may wait for its printer before it is cancelled (60 minutes; 0 means never) |
| **Notifications** | Messages inside the local network when a print finishes or a printer needs attention |
| **Users** | People and their roles, and a new password for someone who has forgotten theirs |
| **Remote access** | Whether the app can be used from outside the local network, and who has logged in from there |
| **Firmware** | Which firmware the printers run and which version you have approved. Off until you switch it on under Features |
| **Power** | Relays that switch the power to a printer or a rack. Off until you switch it on under Features |
| **Slicing** | The slicer service, its profiles and OrcaSlicer in the browser |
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

An administrator can turn the button off on the same page.

## 9. Making it your own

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
