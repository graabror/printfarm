# A two-way link between the app and OrcaSlicer on a PC (study 2026-12-07)

Asked by the operator 2026-12-07: OrcaSlicer runs on a PC on the same local network as the app. What can OrcaSlicer send to the app, and what can the app give back, **without changing OrcaSlicer**?

**Status:** K1 and K2 are built as the feature Slicer link ([features/slicer-link.md](../features/slicer-link.md)); K3–K5 are open ([roadmap.md](../roadmap.md)). The study below is kept as it was written.

This is a study with a proposal. When it was written nothing was built, and nothing was tried against a running OrcaSlicer. It builds on the upload proposal in [orca-gui.md](orca-gui.md).

## How it was done

OrcaSlicer's source was read on the main branch on 2026-12-07 (the repository now answers as `OrcaSlicer/OrcaSlicer`). Files read: `src/libslic3r/PrintConfig.cpp`, and in `src/slic3r/Utils`: `PrintHost.hpp`, `OctoPrint.cpp`, `Repetier.cpp`, `Moonraker.cpp`, `IPrinterAgent.hpp`, `NetworkAgentFactory.cpp`, `MoonrakerPrinterAgent.cpp`; in `src/slic3r/GUI`: `PrinterWebView.cpp`, `MainFrame.cpp`, `Downloader.cpp`, `GUI_App.cpp`. The lines named below were read; the files were not read from end to end.

The main branch is ahead of the releases. Checked against the tags: the print host settings below are in 2.3.1 and later, and the Moonraker printer agent is in 2.3.2 and later. The VM's slicer image runs 2.5.2. What a given release does with them is not tried.

## What every connection carries

OrcaSlicer has four ways to talk to something that is not a Bambu printer on Bambu's own plugin.

### 1. A print host

A printer preset can name a print host: an address, a type and a key. The interface every type follows (`PrintHost.hpp`) is small: test the connection, upload a file, and optionally list **groups**, **printers** and **storage places**. Nothing in it asks for status, loaded filament or profiles.

| Type | To the host | Back from the host |
|---|---|---|
| OctoPrint | `GET api/version` as the test; `POST api/files/local` with `file`, `path`, `print` (`true` for "upload and print") and sometimes `plateindex`; the key in `X-Api-Key` | Only "the test passed" and "the upload passed" |
| PrusaLink | The same, plus a choice of storage | A list of storage places (`api/v1/storage`), shown as a choice in the upload dialog |
| Repetier | Upload with a `group` and `autostart` | A list of **printers** (`printer/list`), shown as a list to choose from in the preset (the setting is called "Printer"), and a list of **groups** (`listModelGroups`), a choice in the upload dialog |
| Moonraker | `GET /server/info` as the test; upload to `/server/files/upload`; start with `/printer/print/start` | Storage roots (`/server/files/roots`) |
| SimplyPrint, 3DPrinterOS, Obico, PrusaConnect | Their own cloud services, with their own sign-in | Not usable: each is tied to its vendor's service |

**For a Bambu profile** the print host is normally not used. The setting `bbl_use_printhost` ("Use 3rd-party print host: allow controlling BambuLab's printer through 3rd party print hosts") is in the source, so the open question in [orca-gui.md](orca-gui.md) is half answered: the setting exists. What the buttons do when it is ticked is still not tried.

### 2. The Device tab

For a preset with a print host, OrcaSlicer's Device tab is a web view of the host. The address is the print host, or the setting `print_host_webui` ("Device UI: the URL of your device user interface if it's not same as print_host"). The web view puts the preset's key in the header `X-API-Key` of every `fetch` the page makes (`PrinterWebView.cpp`, `SendAPIKey`).

So the app itself can stand in the Device tab: status, the queue and the print dialog, inside OrcaSlicer, with nothing new built. It is the app's own page in a window of its own, not a frame, so the app's rule against being framed does not stop it. Whether the web view keeps the sign-in between starts is not tried.

### 3. A printer agent

Since 2.3.2 a preset can also choose a **printer agent** (the setting `printer_agent`), which is what gives OrcaSlicer live contact with a printer beyond upload. The built-in agents are Orca's own, Qidi, Snapmaker, Creality, Moonraker and Bambu.

The Moonraker agent is the open one: it speaks Moonraker's documented HTTP API. Read from `MoonrakerPrinterAgent.cpp`, it asks for:

- `/server/info`, `/printer/objects/list`
- status: `/printer/objects/query?print_stats&virtual_sdcard&extruder&heater_bed&fan`
- **loaded filament**: `/server/database/item?namespace=lane_data`, one entry per lane with `lane`, `color`, `material`, `bed_temp`, `nozzle_temp` and `filament_id`. OrcaSlicer builds its filament list from it, the way it does from an AMS.
- files and start: `/server/files/directory?path=gcodes`, `/server/files/upload`, `/printer/print/start`
- commands: `/printer/gcode/script`

It also has a web address and a camera address for the Device tab.

This is the only way found that carries **loaded filament and status back into OrcaSlicer's own windows**. It is one address per printer: one OrcaSlicer printer is one farm printer.

The main branch also has printer agents as plugins (`plugin_type = "printer-connection"`, "Python printer-agent plugins" in `NetworkAgentFactory.cpp`). A printfarm agent of our own would be the full answer, but it means installing something in OrcaSlicer, and which release has it was not checked. Out of scope for "without changing OrcaSlicer"; worth a look later.

### 4. A link that opens a file

OrcaSlicer registers the address scheme `orcaslicer://`. A link of the form `orcaslicer://open?file=<address>` makes it download the file from that address to its download folder and open it (`Downloader.cpp`; the same works for `prusaslicer://`, `bambustudio://` and `cura://`). This is what model sites use for "Open in slicer".

So the app can have an "Open in OrcaSlicer" button that works on the PC where OrcaSlicer is installed. The download is made by OrcaSlicer, not the browser, so it carries no sign-in: the address must be good by itself.

## What this gives, set against what was asked

| Wanted | Carried by | Verdict |
|---|---|---|
| Send a sliced file from OrcaSlicer to the app | Print host, any type | Yes. The simple one is the OctoPrint type |
| "Upload and print" | The `print` flag of the upload | Yes, as a request in the app's queue. Never as a start past the queue |
| Choose where it goes (a model, a rack, a row) | Repetier type: the printer list and the groups | Possible. The lists are free text, so the app can answer with "Any free P1S" and its racks or rows |
| See the farm from OrcaSlicer | The Device tab | Yes, as the app's own pages |
| Open a file from the app in OrcaSlicer on the PC | `orcaslicer://open?file=` | Yes |
| Loaded filament of a printer into OrcaSlicer | Moonraker agent, `lane_data` | Possible per printer. Untried, and uncertain for Bambu profiles |
| The farm's profiles into OrcaSlicer | Nothing | No. No connection carries profiles. The project file of a slice job carries them ([orca-gui.md](orca-gui.md), proposal 3), and the link in 4 can deliver that project |
| The printers of the farm set up in OrcaSlicer by themselves | Nothing | No. A preset per printer or per model is made by hand, once |

## Proposal

In the order of value for the work. Each step stands alone.

**K1. The app as a print host (M).** As proposal 1 in [orca-gui.md](orca-gui.md): the app answers `GET /api/version` and `POST /api/files/local` as an OctoPrint host. The file goes into the archive through the same check as any upload. With `print=true` it also makes a queue request for the file's model, which follows every rule and safeguard of the queue. One preset per model in OrcaSlicer, all pointing at the app.

**K2. "Open in OrcaSlicer" on the PC (S).** A button on the file page and on a failed slice job, beside the download: an `orcaslicer://open?file=` link to an address that is good once and for a few minutes, made for the person who pressed it. It delivers the project with the farm's profiles in it, which is the nearest thing to "profiles from the app".

**K3. The app in the Device tab (S).** No code to begin with: a paragraph in the guide on setting "Device UI" to the app's address. Then, if it is used, a narrow view of Status and the queue that suits a tab inside another program.

**K4. Choose the destination in OrcaSlicer (M).** Answer as a Repetier host as well: the printer list is "Any free [model]" per model, the groups are the racks (and the rows, when they are in use). The upload then carries the choice, and "upload and print" can be limited to a rack or a row. To decide after K1 has been used: it may be enough to choose in the app.

**K5. Loaded filament into OrcaSlicer (M to L, uncertain).** An address per printer under the app that answers the Moonraker calls the agent makes, with `lane_data` filled from the trays the app already reads. Reasons to wait: it must be tried by hand first whether a Bambu profile can use the Moonraker agent at all; it is one OrcaSlicer printer per farm printer, which suits ten printers and not a hundred; and the agent also sends commands and starts, every one of which the app would have to refuse or turn into a queue request.

Not proposed: anything that writes into OrcaSlicer's settings folder, and anything through the cloud host types.

## Rules the link must keep

- **Off until an administrator switches it on**, as a feature under Settings › Features.
- **A key per person**, made by an operator for themself. The app stores only its hash, the log names the person, the key can be removed, and a key gives upload and a queue request and nothing else. Where login is off: one shared key made by an administrator.
- **A start never goes past the queue.** "Upload and print" is a request, with the same checks as "Print" in the app. A confirmed transfer and a confirmed start stay different states.
- **Nothing about the printers leaves the app**: no addresses, serial numbers or access codes in any answer. OrcaSlicer talks to the app, never to the printers.
- **Limits as for any upload** (size, type), and a limiter on wrong keys like the one on the login.
- **The one-time address in K2** names one file, for one person, once, for a few minutes, and is in the log.
- The key travels in a header on the local network. Where the app has a certificate, OrcaSlicer has `printhost_cafile` for it; without one, the key can be read by whoever can listen on the network. The guide must say so.

## To try by hand before anything is built

On a PC with OrcaSlicer (which version is noted), against any address that answers:

1. A Prusa preset with an OctoPrint-type host: do "Upload" and "Upload and print" appear, and what do they send?
2. A Bambu preset with "Use 3rd-party print host" ticked: do the same buttons appear, and is Bambu's own send still there?
3. Does a host address with a path in it (`http://server:8100/orca/p1s`) work, for the test and for the upload?
4. `orcaslicer://open?file=http://…` from a browser on the PC: does OrcaSlicer open the file, and does it accept an address on the local network without a certificate?
5. "Device UI" set to the app: does Status show, and is the sign-in kept after OrcaSlicer is closed and opened?
6. For K5 only: can a Bambu preset choose the Moonraker agent, and what does the filament list then show?

### The stand-in server for the trials

`scripts/orca_probe.py` answers as an OctoPrint, PrusaLink, Repetier and Moonraker host and prints every request it gets: the address, the key, the form fields, and the name and size of an uploaded file. It needs only Python, not the app. It starts nothing and talks to no printer, and it drops the uploads unless `--keep` names a folder. Anyone on the network can reach it while it runs, so stop it when the trials are done.

```
python3 scripts/orca_probe.py --log probe.log
```

It prints the address to use. Then, in OrcaSlicer on the PC:

| Trial | Do this | Look for |
|---|---|---|
| 1 | A Prusa preset: the connection button beside the printer, host type OctoPrint, the probe's address, any key, "Test". Slice something and send it, once with and once without "print" | The test passes; the log shows `POST …/api/files/local` with `print = true` or `false` |
| 2 | A Bambu preset: tick "Use 3rd-party print host" in the printer settings (advanced), then as trial 1 | Whether the upload button is there, and whether Bambu's own "Print plate" still is |
| 3 | Put a path after the address, for instance `http://<address>:8765/farm/p1s`, and repeat the test and one upload | The log shows the path in front of `api/version` and `api/files/local` |
| 4 | Open the probe's address in a browser on the PC and press the three links | OrcaSlicer opens with a 10 mm cube; the log shows the file being fetched |
| 5 | Set "Device UI" to the probe's address and open the Device tab. Close OrcaSlicer, open it, look again | The page shows; the visit number goes up after the restart; the key line shows the preset's key |
| Also | Host type Repetier: does the "Printer" list show "Any free P1S", and does the upload dialog offer the groups? Host type "Octo/Klipper" (there is no Moonraker type): the same test and upload | The log shows `printer/list`, `listModelGroups` and the `group` field of the upload |
| 6 | Only if K5 is wanted: a preset with the printer agent set to Moonraker and the probe as its address | The log shows `lane_data` being asked for, and OrcaSlicer's filament list shows black PETG and white PLA |

A line marked `NOT KNOWN` in the log is a request the probe has no answer for. Those lines are the most useful ones to send back, with the OrcaSlicer version.

## What the trials showed

Tried by the operator 2026-12-07 with OrcaSlicer 2.5.3 on a Mac, against the stand-in server on the same machine. Trial 6 (the Moonraker agent, for K5) was not done, and nothing was tried across the network or against a real printer.

| Trial | Result | What it means for the app |
|---|---|---|
| 1. Prusa preset, OctoPrint host | Works. `GET /api/version`, then `POST /api/files/local` with `X-Api-Key`, `print` = `true` or `false`, an empty `path` and the file. The MK4S file came as plain `.gcode`, not `.bgcode`. Every upload is preceded by a new connection test | K1 as proposed. The archive must take `.gcode` from this road |
| 2. Bambu preset with "Use 3rd-party print host" | Works. The file is a `.gcode.3mf`, and the upload carries one more field, `plateindex` (1 for the first plate). The button is still "Print plate", and the menu under it has only the export choices beside it: on this preset the send goes to the host, not to Bambu's own road | One preset for the app and one for sending directly, for the person who wants both. `plateindex` says which plate to print |
| 3. An address with a path | Works. The path stays in front of both `api/version` and `api/files/local` | The app can give each model its own address (`/orca/p1s`), so nothing is chosen in OrcaSlicer |
| 4. `orcaslicer://open?file=` | Works for a plain address, a percent-encoded one and one with a one-time part. OrcaSlicer fetches the file itself over plain `http`, and sends no key and no cookie when it does | K2 as proposed: the one-time part of the address is the only thing that can say who asked |
| 5. Device UI | The page shows, and the cookie is kept after OrcaSlicer is closed and opened. The tab loads the page twice each time it is opened. The key is not on the page load itself; it comes on the requests the page makes afterwards. The browser is WebKit and calls itself `BBL-Slicer`; the tab was 1512×885 | K3: the tab cannot be signed in by the key alone. The ordinary login page works and is kept |
| Repetier host | The "Printer" list shows the `slug`, not the `name`. OrcaSlicer writes the slug into the address as it is, so a slug with a space gives a request no server can read. With `any-free-p1s` the upload works: `POST /printer/model/<slug>` with `a = upload` and the file in `filename`. The upload dialog offers the groups ("Default", "Rack 1", "Rack 2", "Row A"), asked for with `a = listModelGroups` | K4 can be built: slugs without spaces, so the list reads `any-free-p1s`; the racks and rows as groups |
| Moonraker host | There is no host type of that name in 2.5.3; the choice is "Octo/Klipper", and it sends the same OctoPrint calls as trial 2 (`api/version`, `api/files/local`) | Nothing more to answer for: K1 covers it |

Not seen in these trials: what the upload carries when a group other than "Default" is chosen, "Upload and Print" through Repetier, and a host on another machine.

## To decide with the operator

1. ~~Build K1 and K2 first?~~ Built 2026-12-07: [slicer-link.md](../features/slicer-link.md). The addresses are under `/print-host`, not `/orca`, which the OrcaSlicer in the browser already has.
2. ~~"Upload and print": a queue request, or only a file in the archive?~~ Both (operator 2026-12-07): the file in the archive, and a send through the queue.
3. K3: only the paragraph in the guide for now?
4. K4 and K5: wait until K1 has been used on the farm?
