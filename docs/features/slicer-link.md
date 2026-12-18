# Slicer link: OrcaSlicer on a PC and the app

OrcaSlicer on a PC on the local network sends files to the app as it would to a print server, and the app can open a file in OrcaSlicer on the PC. The study behind it, with what was tried by hand in OrcaSlicer 2.5.3, is [orca-link.md](../design/orca-link.md); this page is how it works now. It is steps K1 and K2 of that study.

Off until an administrator switches it on under Settings › Features ("Slicer link"). Off, every address below answers "not found".

## What a person does

1. **Settings › Slicer link**: make a key, or read the one that is there. It stays the same until it is revoked.
2. In OrcaSlicer: the connection button beside the printer, host type **Octo/Klipper**, the address for the printer's model from the table on the page, the key as the API key; or import a ready profile from the same page instead. For a Bambu preset, "Use 3rd-party print host" is ticked first, in a preset of its own.
3. Slice, and send with **Print**. "Upload" puts the file in the archive. "Upload and Print" also sends it to a printer.

On a file's page and on a failed slice job, **Open in OrcaSlicer** opens the file in OrcaSlicer on the PC the browser runs on.

## Sending to the app

| Address | Answer |
|---|---|
| `GET /print-host/api/version` | The connection test. The text starts with "OctoPrint", which OrcaSlicer's test requires |
| `POST /print-host/api/files/local` | The upload: the fields `file`, `print`, `path` (not used) and, from a Bambu preset, `plateindex` |
| `…/print-host/m/<model>/api/…` | The same, for one printer model: `p1s`, `core-one`, `core-one-l` (the model in small letters, anything else as a hyphen) |

- **The file** goes into the archive through `Archive.add`, the same check and the same size limit as an upload in the app, in the name of the key's owner.
- **`print = true`** is "Print" in the app with "any free printer": the same plan (`plan_send`), the same checks and the same send (`do_send`), with `source = 'slicer'` on the request. The address decides the model; without a model in the address it is any printer the file fits. The start itself is the queue's work, with every rule a send from the app has.
- **What a person would have to confirm in the app is not confirmed for them.** When no printer is free, when a printer is not ready, or when the file would need "Send anyway", nothing is sent: the file stays in the archive and the answer is `409` with a sentence OrcaSlicer shows ("The file is in the archive. It was not sent to a printer: …"). The same when another plate than the first is chosen, since the app prints the first plate.
- No answer names a printer's address, serial number or access code. OrcaSlicer talks to the app and never to a printer.

## The key

- One key per person (`host_keys`, schema 39 and 40), made by the person under Settings › Slicer link. Operators and administrators can make one.
- **With login off there is one key for the installation** (owner `shared`): every device sees the same key on the page, and the log names no person. Such a key stops working when login is required of everyone.
- **A key stays the same until it is revoked** (operator 2026-12-07): several PCs, and with login off every device, use the same key, so nothing replaces it by itself. "Revoke the key" on the page removes it; a new one can then be made, and every OrcaSlicer needs the new one. An administrator sees every key (its owner, its last four characters, when it was made and last used) and can revoke any of them.
- A request is checked against the key's SHA-256 hash. The key itself (24 random bytes) is kept sealed with the installation's own key (`SecretBox`, as the printers' access codes are), so that the owner's page can show it and put it into profile files. It is shown to its owner only; the administrator's list shows the end of it.
- A key stops working when it is revoked, when its owner is switched off, deleted or no longer an operator, and when the feature is off. Deleting a user removes their key, so a new user with the same name does not get it.
- The key gives the two things above and nothing else: no page, no list, no control.
- Ten wrong keys from one address and that address waits a minute (`429`).
- The key travels in the `X-Api-Key` header. Without HTTPS it can be read by whoever can listen on the network; the page says so.

## Ready profiles for OrcaSlicer

The page with the key also offers a printer profile per model and nozzle the farm has, one at a time or all in a `.zip` (`POST /settings/slicer-link/profiles`). A profile is the file OrcaSlicer itself writes when the same is set up by hand: it inherits OrcaSlicer's own profile ("Bambu Lab P1S 0.4 nozzle", "Prusa CORE One 0.4 nozzle", named by the same rule as the slicer service uses), and sets the host type, the address for the model, the key and, for a Bambu printer, "Use 3rd-party print host". It is imported with File › Import › Import Configs, and is then in OrcaSlicer's printer list as "printfarm P1S 0.4 nozzle".

- The key is in the file, so the file is a secret: it goes only to those who may send to the farm. The download is in the log (`slicer_link.profiles`). When a key is revoked, the files made with it stop working, and new ones are downloaded.
- A nozzle other than 0.4 mm gets a profile when a printer of the model has reported it.
- The profile needs OrcaSlicer to have the vendor's own profiles installed; a model OrcaSlicer does not know cannot be imported.
- Tried by the operator 2026-12-07 with OrcaSlicer 2.5.3 on a Mac: the `.zip` with P1S, H2S, CORE One and CORE One L was imported, and OrcaSlicer added its own extruder fields to each. With login off, one shared key was made and stayed readable on the page; importing the `.zip` again replaced the profiles of the same names, and the connection test and "Upload" then worked with the shared key (the log names the owner as `shared`). After "Revoke the key" the connection test in OrcaSlicer was refused. A new key with new profiles after a revoke has not been tried with OrcaSlicer.

OrcaSlicer cannot fetch profiles from a server by itself, and it slices for one chosen printer at a time. Slicing for every model at once is the app's own slicing ([slicing.md](slicing.md)): upload the model or the project as a source file.

## Opening a file in OrcaSlicer

`POST /print-host/open` (an operator's session and CSRF token; `{"file_id": n}` or `{"slice_job": n}`) answers with `orcaslicer://open?file=<address>`. The address is `/print-host/fetch/<ticket>/<name>`:

- good **once**, for **two minutes**, for **one file**; the ticket is kept in memory as a hash and is gone after a restart;
- fetched by OrcaSlicer without a session and without a key, so the ticket is the only proof;
- logged twice: who asked (`slicer_link.open`) and that it was fetched (`slicer_link.fetch`).

For a failed slice job the file is the project with the farm's profiles in it, when there is one, and otherwise the source file. The file name in the address has only letters, digits, `.`, `_` and `-`, because OrcaSlicer reads the address as it is.

The button is a script (`common.js`) and not a form: the page's content policy lets a form lead only to the app itself.

## Local network only

Both directions answer `403` to a client that is not on the local network, also when remote access is on. A key is weaker than a login from outside, and OrcaSlicer on a PC is on the farm's network. A PC on a VPN with a private address is on the local network and can use it; one with a public address, or in `100.64.0.0/10`, counts as outside and cannot: upload the file in the browser instead.

## In the log

`slicer_link.key_made`, `slicer_link.key_revoked`, `slicer_link.profiles`, `slicer_link.upload` (the file), `slicer_link.print` (the request and the printer), `slicer_link.open`, `slicer_link.fetch`. Sends from OrcaSlicer have the device `orcaslicer`.

## Not built, not tried

- Tried by the operator 2026-12-07 with OrcaSlicer 2.5.3 on a Mac against the app with simulated printers on the same machine: the connection test, "Upload" (the file was in the archive, read as a Bambu file), "Upload and Print" with no printer free and without a warning (OrcaSlicer showed the app's sentence, and nothing was sent), and "Open in OrcaSlicer" on a sliced file.
- OrcaSlicer shows the `409` as "Error uploading to print host", though the file is in the archive. The sentence says so; answering "done" instead would hide that nothing was sent.
- A sliced `.gcode.3mf` opened from the app makes OrcaSlicer ask "project or geometry": as a project it shows the model, as geometry it fails. That is OrcaSlicer's own question for any `.3mf`.
- Not yet tried: "Upload and Print" that does send (seen only in the tests and with a stand-in for OrcaSlicer's request), a PC on another machine than the app, HTTPS, a real printer at the other end of the queue, and a Prusa preset against the app.
- The app in OrcaSlicer's Device tab (K3), choosing a rack or a row in OrcaSlicer (K4) and loaded filament in OrcaSlicer (K5) are in the study and not built.
- `.gcode` from a Prusa preset is taken as any upload is; OrcaSlicer 2.5.3 sent plain `.gcode` for an MK4S, not `.bgcode`.
