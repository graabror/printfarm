# Changelog

New entries are in English from 2026-12-06. Older entries are kept in Norwegian as they were written. The section for a version is used as the release notes ("What's new" in the app, `packaging/release.py`).

## 1.0.11 (2026-12-08)

- **Projects** (off until switched on under Settings › Features): an order with parts and a target count for each, made by printers that take one plate at a time.
  - **Files:** drop one or more files on a part. A sliced file is shown per printer type; a source file (STL or 3MF) plus a material is sliced by the app for each printer type the project uses. A table lists layer height, walls, infill, supports, time and parts per plate for each type and flags what differs, and each file is approved before it is used (**Approve all alike** approves those that match). Parts per plate is read from the file where it says.
  - **Slicer settings** (folded away on a part): choose the part's own process profile, or one per printer type. Until then the defaults from Settings › Slicing are used, and a 3MF project keeps its own settings for the same printer brand. Changing a profile slices again, and the new files wait for approval while the approved ones keep working.
  - **Printers:** reserve rows, racks or printers for a project, or share them in a pool. A printer that has been cleared takes the next plate by itself, following priority and which projects were started first.
  - **Clearing a plate:** one tap on the tile, **Accepted** or **Rejected**, counts the plate, releases the printer and lets it take the next one, with Undo for 10 seconds. Several printers can be cleared at once from Select or Attention. A failed print counts as Rejected by itself. A plate nobody cleared counts as Accepted (assumed) when the printer is started again from its own screen.
  - **Overview:** done of target, pace, share Rejected, what needs a person, parts per day, printers now, the printers with the most Rejected, filament and printer hours, and when the project will be finished. The TV wall shows a band with every active project. The plate log can be filtered and downloaded as CSV. **Copy project** for a repeat order.
  - See `docs/features/projects.md`, also for a known limit after the app has been down.
- **The door as the ready signal** (Bambu Lab H2S and P2S, off by default; turn it on per printer type under Start rules or per printer): when the door of a finished printer has been open for at least 5 seconds and is closed again, the tile says "Cleared by the door" with **Undo** for 30 seconds, and "Has the part been removed?" is not asked. After the 30 seconds a hold after a failed, cancelled or early-stopped print is released. Nothing starts because of the door. See `docs/features/door-ready.md`.
- **Import printers from a file:** under Settings › Printers, **Import from file** gives a template (Excel or CSV) with one printer per row. After the upload every row is shown as New, Update, Unchanged or Error with the reason before anything is saved. A printer already here is updated, and an empty cell keeps what it has, also the access code. **Printers already in printfarm (.xlsx)** gives the template filled in, without access codes, for changing many at once. The file is not kept, and access codes are never shown back. `import-printers` on the command line reads the same template.
- **Last contact:** a tile without a connection says when the app last reached the printer ("Last contact: 11:40", "yesterday 11:40", "3 days ago"), also after a restart or an update.
- **Drag and drop** on every file upload; on the file archive a file can be dropped anywhere on the page.
- **Slicing a 3MF project** keeps its own settings (layer height, walls, infill, supports) when it was made for the same printer brand.
- **Texts:** Norwegian says «skriver» everywhere, and «Godtatt» for an accepted plate. The Ukrainian texts were reviewed against the English, about 400 of them are clearer, and the same word is used for the same thing. Numbers with decimals use the language's decimal sign. A printer that gives no job name shows no "unknown" line. Setting the light or speed to what it already is says so instead of "sent". The Attention heading says it counts printers. Buttons that repeat on many tiles carry the printer's or file's name for screen readers.
- **Security:**
  - A Prusa `.bgcode` file whose metadata unpacks to more than 4 MiB is refused at upload, and a G-code file with very long lines is no longer read in a way that could hold the app for minutes.
  - A form token or Origin with characters outside ASCII is refused like any wrong one (403) instead of giving an internal error.
- Simulated (2026-12-08): Projects with simulated printers (clearing, taking the next plate, Rejected by itself, the overview, forecast and wall band); uploading and slicing in a project on a copy of a real database with OrcaSlicer 2.5.3; the door field read from a real H2S and P2S, and the door cycle in the simulator; the new pages on screen on a desktop and phone width, in Norwegian and English; the database changes tried on a copy of a real database. Slicing with a part's own profile, drag and drop and the import template in Excel, LibreOffice or Numbers are covered by tests only.
- Physically verified: not yet.

## 1.0.10 (2026-12-08)

- **Archive a printer you no longer use** (Settings › Printers): it is no longer connected and leaves Status, its history is kept, and archived printers wait in their own part at the bottom of the page until you restore one. This replaces "Disable".
- **Export chosen printers** to a file with their addresses and, with a passphrase, their access codes, and import it on another farm under Settings › Backup. Their place in a rack stays behind. From the command line: `export-config --printers`; an id it does not know stops the export. The page says how many printers are ticked, keeps the ticks when the export is refused, and warns that the printers stay connected here until you archive them.
- **Help in your language:** when the guide has been translated into the language a device is set to, Help shows it in that language; until then it shows the English guide and says so, as before. Translated guides for users and operators are kept in `docs/uk/` (`scripts/translations.py`).
- **Settings › Update:** a waiting installation of a version that already runs, for example after the same version was installed by hand, is removed by the app, which says so, instead of ending as "Failed". The helper says "Not needed" if it meets one first (Docker: copy the new `printfarm-update` over the old one). A Failed or Rolled back message can be closed with **Close**.
- **A clear reason when the slicer has no process profile** for the printer: the slice job stops with "The slicer has no process profile for this printer." instead of "Internal error in the slicer."
- **Skip to content:** on every page, the first press of Tab shows a link that jumps past the top bar to the page itself, so someone using the keyboard does not have to go through the whole menu each time.
- On the Status page, the red **!** of a printer with an error now takes the place of the coloured dot by the name. With a long name it could stand outside the card.
- The language switch on a page that answers a form, such as a refused export, goes back to the page the form was on. It used to lead to an error page.
- Simulated: archive, restore and export of chosen printers tried in the simulator (2026-12-08), also the count of ticked printers, the ticks kept after a refused export, and the warning that exported printers stay connected; the update request in the tests with the Docker helper and the Update page (2026-12-08).
- Physically verified: not yet.

## 1.0.9 (2026-12-08)

- **Help is in the top bar of every page**, beside Settings, and opens the guide at the part about the page you are on. It is no longer a page inside Settings.
- **The Settings menu is in groups**: General at the top, then Farm (printers, racks, start rules, error codes, power, firmware), Slicing (slicing and the slicer link), Access (users, remote access, notifications) and System (features, update, backup, texts, log, feedback, about). The pages and their addresses are the same.
- On a phone the Settings menu folds to one line with the name of the page you are on, so the page itself is on the first screen. Press the line to see the menu.
- Settings › Printers: the guide for getting a printer onto the network is a line under the heading, "See how to connect a new printer", and no longer looks like one of the buttons.
- Settings › General: "Set up as TV" is now "Set up as a wall screen", and "Reset this device" is a button, standing apart from the two beside it.
- **One way to show the button that finishes the job:** under Settings, the button that saves or completes a form is the highlighted one on every page (Update, Slicing, Error codes, Backup and Feedback were uneven).
- Settings › Printers has one button, **+ Add printer**. The make is chosen at the top of the form.
- Settings › General is three parts: your account, the language, and **This device** with theme, start page, notifications, the wall, the printer cards and the background messages together. Nothing has changed in what they do.
- Settings › General has everything about language in one panel: the language **on this device**, and, for an administrator, **Language switch on every page**, marked "For everyone", with a line that says whether the switch is on and which languages it offers.
- Settings › Backup is three parts: **Backups** (make one, the ones on this machine, the copies from before updates), **Restore**, and **Move the setup to another farm** (was "Setup: export and import").

## 1.0.8 (2026-12-07)

- **"TV view" is now called "Full screen"**, and what does not fill the screen stands in the middle of it. "Everything on one screen" fits the screen again; it could end up as three narrow columns.
- **Pictures of the printer models are back on the tiles**: the H2 series, the other enclosed Bambu models, CORE One and CORE One L, the MK4 family and the XL. Your own pictures in `printer-images` in the data folder still replace them.
- New, off until you switch it on (Settings › Features › Slicer link): send files straight from OrcaSlicer on a PC. Each person has a key under Settings › Slicer link (one shared key when login is off), which stays the same until it is revoked, and puts the app's address in OrcaSlicer as an Octo/Klipper print host. "Upload" puts the file in the archive; "Upload and Print" also sends it to a free printer of that model, through the queue and with the same checks as Print in the app. When the app would have asked you to confirm something, the file stays in the archive and OrcaSlicer shows why. It answers on the local network only.
- The page with the key also gives ready printer profiles for OrcaSlicer, one per model or all in one file. Import one with File › Import › Import Configs, and the printer is in OrcaSlicer's list with the app's address and the key in it.
- New with the same switch: "Open in OrcaSlicer" on a file's page and on a failed slice job opens the file in OrcaSlicer on the PC you sit at.
- Rows of racks, as an optional feature. An administrator switches it on under the new page Settings › Features; it is off by default, and then nothing in the app mentions rows. With it on, Settings › Racks has a part for rows: name a row and put racks in it, in order.
- With rows on, the Status page shows each row with its racks side by side and the racks in no row last. The filter and full screen can show one row, and the rotating TV view shows a row at a time.
- With rows on, the print dialog has a box per row that ticks the printers in it that can take the job now, and "Any free printer" can be limited to a row.
- With rows on, the map has "Place by rows" in edit mode, which lays the racks out row by row.
- The setup file carries the rows.
- Settings › Features also switches Stock, Statistics, Slicing, Firmware, Power relays and the Feedback button on or off. A part that is off is out of the menus and its pages cannot be opened; what it has stored stays. Stock, Statistics, Slicing and the Feedback button are on as before.
- A farm with a long history is fast again. The queue read every print request ever made, on every round, and the other pages waited for it. Measured with a year of history (220 000 jobs): the Jobs page took 9 seconds and other pages stalled for 6 seconds at a time; now the Jobs page takes 0.02 seconds and nothing stalls. A request whose copies have all started is marked as closed, and jobs and job events have the indexes they lacked. The Files page counts how often each file is printed from an index (0.09 seconds a visit before, 0.004 now).
- The Stock page shows 200 lines at a time, with "Show 200 more" below the list. The sums, the filter counts and the CSV file still cover everything. Measured with 1 500 items in four places: the page was 9.5 MB, and is 0.9 MB now.
- Moving a request up or down in the queue now moves it past the next waiting request. Before, finished requests counted as places in the order, so a move could seem to do nothing.
- Changed: Firmware and Power, which were out of the Settings menu, can now be switched on under Features. Until then their pages do not open; before, they answered on their addresses.
- Changed: the switch for the Feedback button has moved from the Feedback page to Settings › Features. The setting itself is kept.
- Corrected: moving or removing a waiting file left you on Status. You now stay on the waiting list.
- Tried: everything in this version is tried in the simulator and by the tests, on a simulated farm of 96 printers. The slicer link is tried with OrcaSlicer 2.5.3 on a Mac against simulated printers on the same machine, not yet across a network or with a real printer. None of it changes what is sent to a printer, and none of it is tried on a real farm yet.

## 1.0.7 (2026-12-07)

- With a large log, opening Log or Statistics no longer makes the other pages wait. The two pages read on a connection of their own. Measured with 800 000 log events: other pages waited up to 6 seconds before.
- The Log page fetches only the lines it shows. Measured with 800 000 events: 0.5 s before, under 0.01 s now.
- The Statistics page reads only the chosen period from the log, not the whole log, and the database counts the prints. The numbers are the same as before, checked against the old calculation on the same data.
- The simulated printers keep the pace of real ones: a simulated print takes the 45 minutes it shows, and an idle simulated printer drops off the network every 20 to 90 minutes. Before, a demo with 96 simulated printers wrote 134 000 log lines a day.

## 1.0.6 (2026-12-07)

- Corrected: the Status page no longer jumps to the top when it is scrolled down and the printers send new status. It happened most with "Everything on one screen" zoomed in.
- Corrected: Settings › Texts shows the chosen language or selection as soon as it is picked in the list. Before, nothing happened until "Filter" was pressed.

## 1.0.5 (2026-12-07)

- The print dialog groups the printers by rack, and each rack has one box that ticks every printer in it that can take the job now.
- The print dialog has a box "Record a timelapse" for Bambu Lab printers. It is off unless ticked, as before. Not yet tried on a printer.
- A printer that is connected but sends no status is no longer shown as "Connected · Updated now". After 30 seconds it comes under Attention with "Sends no status", and the panel says what to check; for a Bambu printer that is the serial number.
- The printer's settings page warns when a Bambu Lab serial number does not have 15 characters. It is saved all the same.
- The printer panel on the Status page has a shortcut to the printer's settings page. Operators can now open that page and change a printer's settings; adding and deleting printers is still for administrators.

## 1.0.4 (2026-12-07)

- Racks have levels. A printer stands on a level of its rack (1 is the bottom shelf) and at a place in the row. Settings › Racks shows each rack shelf by shelf; move a printer by dragging it, by tapping it and then where it goes, or with the arrow keys. A level has no gaps: the others move along.
- The Status page and the map show a rack with levels one row per level, the top level first, with empty places where a level is shorter than the longest. "Any free printer" follows the same order.
- Level and place can be set on the printer's page, and both follow the setup export.
- Settings › About links to the source code and to the licences of other people's software in the app. The "created by" screen is redone as a demo: the portrait is an ellipse on the centre line, colour bars move behind the name, and the scrolling line rides a wave and is on screen from the start.
- Dropping a printer on a place that is taken no longer swaps the two; it goes in there and the others move along.

## 1.0.3 (2026-12-07)

This version replaces 1.0.0, 1.0.1 and 1.0.2, which are withdrawn and can no longer be downloaded.

- **Installing is one line to paste, in three ways.** The README and one short page per way say what to paste and what you then see: on Linux with internet, with Docker Compose, and from a USB stick without internet. What was on the old pages about daily use, rolling back and removing is still there, in `deb.md` (was `install.md`), `docker.md` and `usb.md`.
- **Docker Compose in one line.** A small script makes the folder, fetches the image from ghcr.io and starts printfarm: `install-docker.sh` for Linux and Mac, `install-docker.ps1` for Windows. Pasting the line again updates. Tried on a Mac; not yet on a Linux machine or on Windows.
- **The portrait under Settings › About is text only.** The photo it was made from is no longer part of printfarm, and the "Show photo" button is gone.
- **The images are on ghcr.io,** public, for amd64 and arm64. `compose.ghcr.yaml` takes the port on the machine from `PRINTFARM_HOST_PORT`.

## 1.0.2 (2026-12-07)

- **Docker: an update from the app no longer fails where the app has a fixed network address.** The update helper checked the package in a second container of the same service, which cannot start when the service has a fixed address in the compose file; the update then stopped with "The package did not pass the check" and nothing was changed. The check now runs in a container of its own, without a network. To get this on a server that already runs, copy `printfarm-update` from the new Docker folder over the old file.

## 1.0.1 (2026-12-07)

- **Old update files are removed.** printfarm removes update files that are not newer than the running version when it starts, and "Remove old versions" under Settings › Update does it at once. Before, every update left its file behind.
- **Less left behind after an update.** The five newest backups from before an update are kept, and with Docker the update helper removes printfarm images older than the previous one. To get this on a server that already runs, copy `printfarm-update` from the new Docker folder over the old file.
- The button for a USB stick under Settings › Update is called "Check USB stick".

## 1.0.0 (2026-12-07)

The first public version. Much of what is new since the betas is tried in the simulator and in containers, not yet on real printers and machines: the list is in [docs/release-1.0.md](docs/release-1.0.md), and what is tested per printer model is in [docs/compat-matrix.md](docs/compat-matrix.md).

- **Update channels.** Settings › Update › "Look for new versions" is off by default, so printfarm contacts nothing outside the house. Choose Stable or Beta, and it asks GitHub for the list of versions once a day, says when one is available and downloads the update file when you press Download. The file is checked against its signature like an uploaded one, and nothing is installed until you press Install.
- **printfarm is licensed under the AGPL-3.0.** The licence is in `LICENSE`, and what the packages are built with is in `THIRD_PARTY.md`.
- **Safety note in the README:** printing without supervision is a fire hazard, and printfarm is not a safety device.
- **The Feedback button can be turned off.** It is on until an administrator turns it off under Settings › Feedback. printfarm sends nothing by itself: the page says how to export the reports as a ZIP file and carry it on a USB stick when the app has no internet.
- **The USB installer asks who must log in** the first time printfarm is installed: nobody, only from outside the local network (the default) or everyone. It then makes the first administrator. An update asks nothing and keeps the setting.
- **The USB installer can install printfarm with Docker** on a new machine that is online. Put the Docker folder next to the installer on the stick, and it asks: simple, or with Docker. It installs Docker from Docker's own package source if the machine has none, starts printfarm in `/opt/printfarm-docker`, and can turn on automatic slicing when the slicer image is in the folder. It never changes an installation that is already there. Tried in a container (Ubuntu 24.04, arm64), not on a machine.
- **The USB installer can move a printfarm installed the simple way to Docker**, on the same machine and only when you choose it. It sets up the Docker side first, stops the installed printfarm, takes a full backup (with a copy on the stick), restores it into Docker with the same key and login settings, and checks that the printers and jobs are all there. The address stays the same. If a step fails, the earlier installation is started again as it was; it is never removed. Tried in a container only, from 0.4.0-beta.10.
- **A USB stick for a printfarm machine without a network.** The new tool `printfarm-stick` (for Windows, and for macOS and Linux) runs on a machine that is online and puts Docker's own packages next to the installer. For Debian and Raspberry Pi OS it also brings `iptables` and `nftables`, which Docker needs and those systems may lack. The installer checks that everything is signed by Docker and Debian and that the machine has what is needed, and then installs Docker from the stick. Tried in containers (Ubuntu 24.04, Debian 12 and 13, arm64), not on a machine and not on Windows.
- **The build tool can bring the full OrcaSlicer for the browser.** `printfarm-stick` asks, and with yes it fetches the image from its own source to the stick (about 1.3 GB per processor), without Docker on the machine that builds the stick. The installer can turn it on, behind printfarm's login (see above). Optional, and not part of the packages.
- **The full OrcaSlicer in the browser, behind printfarm's login** (Docker). The new profile `orca-gui` runs OrcaSlicer beside printfarm with a gate in front: operators open it with "Open OrcaSlicer", and nobody else gets in. The project of a failed slice job is already in its folder, and a file exported there comes back with "Use this file" on the file page, through the same check as an upload. The OrcaSlicer image is fetched from its own source and is not part of printfarm. The USB installer asks about it in the Docker way, and takes the image from the stick or from its source. Tried in containers, not yet in a browser by a person. See "The full OrcaSlicer in the browser" in the Docker guide.
- **Slice for every model with one tick.** The slice form on a source file has "Select all" above the models, on the file page and in the file panel. Each model and nozzle gets its own slice job, as before.
- **Ubuntu 26.04** is on the list for the `.deb` and the USB installer. Tried in a container (arm64), not on a machine.
- **Firmware and Power are out of the settings menu** until they are in use. The pages are still there on their addresses.
- **A button to the full OrcaSlicer in the browser.** If you run OrcaSlicer with a web interface on your network, an administrator adds its address under Settings › Slicing, and the Files page and failed slice jobs get "Open OrcaSlicer". Without the address the page says that this is possible. Optional, and not part of the packages.
- **Slicing for the Prusa XL, XL 2T and XL 5T.** The app now finds the slicer's profiles for the XL family. OrcaSlicer has no profile for the XL 2T, so it is sliced with the XL 5T profile and a job from the app uses head 1. Tried against the slicer, not on a printer.
- Status: a long printer name in the last column no longer makes the page scroll sideways.
- The full OrcaSlicer: the exchange folder is not stopped by a named pipe or a link left under the app's own file names, the gate makes a new certificate when the saved pair does not fit, and the installer turns the gate key off when OrcaSlicer could not be added.
- **Settings › About**: the version, the licence and a "created by" screen in the style of the small tools of around 2000, with an ASCII portrait and a tune made in the browser. The music plays only after a press.
- Documentation reviewed against the code: the start safeguards, the tile actions and the update guide now describe the app as it is ("Plate cleared" and the waiting time were removed in November), and menu names match the app.
- A build from uncommitted changes is marked `-dirty` (was `-endret`).

- **The pictures of printer models are no longer part of printfarm.** The tiles show line drawings. An installation can show its own pictures by putting them in the folder `printer-images` in its data folder (the configuration guide has the names).
- **The file archive is inside the full OrcaSlicer, and what you save there is in the archive.** In OrcaSlicer the folder `printfarm › archive` shows the archive with its folders. Open files from there; save in one of the folders, and the file is under Files in the same folder a few seconds later, marked "From OrcaSlicer". Nothing deleted or changed in OrcaSlicer changes the archive. An installation from before needs two lines in `compose.yaml` (the Docker guide says which). Tried in tests and on the folder level; not yet by a person in OrcaSlicer.
- Closing the window of the full OrcaSlicer no longer leaves an empty screen: it starts again within a few seconds.
- Corrected: a job waiting in the start queue could start on a plate with a finished part when the app was restarted and someone had printed from the printer's screen in the meantime. The app now remembers across a restart what the printer showed, and takes the job out of the queue. Simulated.
- Corrected: a start the printer acknowledged but never showed could wait without a word. After 10 minutes it is now under Attention as "Start outcome unclear". Simulated.
- **A send no longer waits for its printer for ever.** A send that has waited one hour because the printer has no contact, old status or the wrong material loaded is cancelled, with a message under Attention. The file stays under Files and can be sent again. Waiting for the start rules does not count. An administrator changes the limit under Settings › Start rules; 0 means never. Simulated; not tried on a printer.
- **The map shows the state with a mark as well as the colour** (printing, paused, error, off, maintenance, unknown), and on a phone the file panel keeps the keyboard and the screen reader inside the panel, as the printer panel does.
- **Removing a waiting send needs operator access.** A viewer no longer has the button on Jobs › Waiting or in the printer panel.
- **The installer checks the addresses before it shows them.** At the end it asks printfarm on every address and port of the machine and lists them in two groups: confirmed (printfarm answered just now) and not confirmed (a `.local` name it could not look up itself). A port that gave no answer is named, and so is an active firewall.
- **A language switch on every page, when you want one.** An administrator ticks the languages under Settings › General, and a small switch (for example EN / УКР) appears at the top of every page for everyone. Off by default.
- **Help in the app.** Settings › Help shows the user guide without internet, with a contents list and a search. It opens at the part about the page you came from.
- **An administrator can set a new password** for a user under Settings › Users. The user is logged out everywhere.
- **"Show" on every password field**, so you can see what you typed before you save it.
- 87 texts that no page used any more are removed from the language files.
- **The update helpers trust the app less.** They run as root, and the app does not. The package is now copied to a folder only root can write to and checked there once more (in Docker by a new container from the installed image) before it is installed; the app's answer is read as plain values and never run; links in the data folder are refused; and the `.deb` helper keeps the program files to go back to in `/opt/printfarm.previous`. Simulated only: not yet tried with a real update.
- **Behind a proxy, visitors count as outside until the proxy is trusted.** A request that carries a forwarding header (`X-Forwarded-For` and the like) from a proxy the app is not told to trust is treated as coming from outside the local network. Before, everyone behind such a proxy counted as local. If you run printfarm behind a reverse proxy, set `PRINTFARM_TRUST_FORWARDED=1` and `PRINTFARM_TRUSTED_PROXIES` (docs/operations/configuration.md).
- "My notifications" is for operators and administrators. A viewer could set an address the app sends to.
- One send or one printer that fails no longer holds back the starts on the other printers; the fault is written to the log once a minute.
- Clearer words in the app: "connection" (not "contact"), "out of date" (not "stale"), "log in" (not "sign in"), "USB stick", "Finished: remove the print".
- Easier to see and to press: form fields have a clearer edge, the state text on a tile without connection has full contrast, a message with a button stays until it is closed, and small buttons are larger on touch screens.

**Documentation**
- New user guide, `app/web/help/user-guide.md`: from opening the app to adding printers, printing, holds and upkeep, in one thread.
- New configuration reference, `docs/operations/configuration.md`: every setting for the app, the gate, the slicer service and the installer, with its default.
- New release routine, `docs/release-checklist.md`, with `scripts/release_check.py` as the one check before a merge to `main`. Tests now fail when a guide names a setting, a Settings page or a button the app does not have.
- Corrected: no page makes a transfer-only job any more. Transfer and start as two steps remain on the page of a job that did not start.
- The `.deb` example for `PRINTFARM_SLICER_URL` showed port 8090; the slicer service answers on 8091.

## Earlier versions

The 0.4.0 betas (2026-11-26 to 2026-12-03) ran only on the first farm. Their notes are in the Git history of this file.
