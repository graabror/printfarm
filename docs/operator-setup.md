# Operator: setting up local access

The app connects directly to the printers over the local network. This document shows how to turn on local access and register the printers **without access codes or passwords ending up in Git, logs or test data**.

printfarm works with **Bambu Lab** printers in LAN Only Mode and **Prusa** printers with PrusaLink, and nothing else. Other makes (Creality, Elegoo, Klipper or Moonraker printers and others) are not supported.

> Menu names can vary with the firmware version. Record deviations in [compat-matrix.md](compat-matrix.md).

## 1. First start-up

```bash
./scripts/start-sim.sh
```

Create the first administrator. The password is typed hidden and must have at least 10 characters:

```bash
.venv/bin/python -m app.cli create-admin --username admin
```

Log in at <http://127.0.0.1:8000>. Under **Settings › Users** you can create more users:

| Role | Access |
|---|---|
| Viewer | See status |
| Operator | In addition send files to printers, cancel sends, control prints, manage projects and clear plates, keep the stock, change a printer's settings and accept its changed certificate |
| Administrator | In addition register printers and users, and change the app's settings |

If you have forgotten the password:

```bash
.venv/bin/python -m app.cli reset-password --username admin
```

Simulated printers are shown in addition to the real ones as long as `PRINTFARM_SIM_FLEET` is set, and it is set by default in the start script. To see only real printers:

```bash
PRINTFARM_SIM_FLEET= ./scripts/start-sim.sh
```

## 2. Where the secrets are

| What | Where | In Git? |
|---|---|---|
| Access code (Bambu), PrusaLink password | `data/printfarm.sqlite3`, encrypted | No, `data/` is ignored |
| Encryption key | `data/secret.key`, file permissions 0600 | No |
| Serial number | The database, unencrypted. Masked in the display and the log | No |

- Secrets are typed only into the app's form. They are never shown again, and an empty field when editing means "keep".
- The log filter replaces known secrets with `***` and masks serial numbers.
- Never take a screenshot of the printer's network menu for issues, chat or Git.
- Back up `data/secret.key` and the database **separately**. Without the key the secrets cannot be read, not even by the app.

## 3. Bambu Lab

The same steps for every Bambu Lab model the app can send to ([compat-matrix.md](compat-matrix.md)):

- tested on a printer: P1S, P2S and H2S;
- assumed, like the tested ones: X1C, X1, X1E, P1P, A1, A1 mini and H2C.

LAN Only Mode is recorded on the P1S, P2S, H2S, X1C and H2C. The menu path below is checked on the P1S; on the other
models the names on the screen are not checked and may differ a little.

1. Give the printer a fixed IP address, for example with a DHCP reservation in the router.
2. Go to **Settings → Network** (WLAN/LAN) on the printer's screen:
   - Turn on **LAN Only Mode**. Note that cloud features and Bambu Handy then do not work.
   - Turn on **Developer Mode**. It is needed for third-party access on newer firmware.
   - Read the **access code** (Access Code, 8 characters).
3. Read the **serial number** under **Settings → Device**. The app uses it for the MQTT topics `device/<serial number>/report` and `.../request`.
4. Go to **Settings › Printers** in the app, press **+ Add printer** and choose Bambu Lab. Fill in the name, the model, IP address, serial number and access code.
5. On the first connection the app stores the printer's TLS certificate, or more precisely its SHA-256 fingerprint. The fingerprint is shown under Printers and on the printer's settings page.
   - If the certificate changes later, the app shows **Certificate changed** and does not connect.
   - Only if you know the cause, for example a firmware update, a reset or a new board, press **Accept new certificate**
     (an operator or an administrator; it asks once more, and the log says who). The button is under Attention and on
     the printer's settings page, and for an administrator also in the printers list.

6. **Preferred feeder** (optional), under **Settings › Printers**, **Edit** on the printer: the app uses it when it holds the material the file needs. Otherwise it picks another slot with the same material, matched on material and colour ([features/multi-filament.md](features/multi-filament.md)).

Ports the app needs from the server to the printer:
- TCP 8883 for MQTT over TLS (status and start)
- TCP 990 for FTPS (transfer), plus the printer's passive data ports. FTPS uses the same certificate as MQTT, and the app checks the fingerprint on both
- For camera pictures, if you use them: TCP 6000 on the P1S, P1P, A1 and A1 mini (JPEG over TLS), and TCP 322 (RTSPS)
  on the X1C, X1, X1E, H2S, H2C and P2S. On the X1C, X1, X1E, H2S, H2C and P2S turn on **LAN-only liveview** on the
  printer's screen, and install the camera add-on (ffmpeg) in printfarm, or those models show no picture

## 4. Prusa (PrusaLink)

Every Prusa model the app knows is reached through PrusaLink in the same way ([compat-matrix.md](compat-matrix.md)):

- a start verified on a printer: CORE One;
- status and transfer verified on a printer: CORE One L, MK4S and XL 2T;
- not tried on a printer: MK4, XL, XL 5T, MINI, MK3.5, MK3.9, MK3.9S, HT90 and HT90 HT. The HT90 models run Klipper
  inside, and whether they answer with PrusaLink is not confirmed.
The menu paths below are checked on the CORE One.

1. Give the printer a fixed IP address, either via Ethernet (**Settings → Network → ETH**) or Wi-Fi.
2. Go to **Settings → Network → PrusaLink** on the printer. Turn on PrusaLink and read the **user name and password**.
3. Go to **Settings › Printers** in the app, press **+ Add printer** and choose Prusa. Fill in the name, the model, IP address, user name and password.
4. Insert a USB stick. The app puts files there and starts them from there. Feeder: the filament loaded on the printer.

Port: TCP 80 (HTTP with Digest authentication).

## 5. Development: registration from a local file

For development and troubleshooting the printers can be in `secrets/printers.local.json`. The folder is ignored by Git and has file permissions 0600. The file is registered or updated like this:

```bash
.venv/bin/python -m app.cli import-printers secrets/printers.local.json
```

Restart the app afterwards. The command never prints secrets.

## 6. Troubleshooting

**Test connection** on a printer's settings page (**Edit**, and **+ Add printer** for an administrator) tries the
address, serial number and code in the form without saving anything. It only asks the printer for its status, and
answers in a line under the buttons: "The printer answers" with the model it names (Bambu Lab), the firmware and the Wi-Fi signal, or what to check
(the code, the serial number, the address, a changed certificate). When a Bambu Lab printer does not name its model
within a few seconds, the line says so; when it names another model than the form, the line warns. An empty code field uses the stored code, unless the
address is new: a new address never gets the stored code, so enter it to test. Operators can test a printer they may
edit, but not a new address. Each test is in the log, with who ran it and the result, never the code. Saving reconnects
the printer at once, so there is no separate refresh.

| The app shows | Probable cause |
|---|---|
| Code missing after a new address | A new address does not keep the stored code: enter it again under **Edit** (see "A new address" below) |
| "Registered as P1S, but the printer reports P2S" | The printer was registered with the wrong model. Bambu Lab printers name their model when the app connects, and the app changes it by itself as soon as the printer is idle and nothing is on its way to it; the printer's panel says so for a day. A read-only printer, a read-only model, a printer in maintenance, or a model the app does not know is changed under **Edit** (the page offers the model the printer names). Until then the file checks use the wrong model |
| Access rejected | Wrong access code or password. On Bambu it can also be the wrong serial number, or Developer Mode is off |
| No connection | Wrong IP, the printer is off, a firewall, or VLAN routing from the server |
| Certificate changed | A firmware update, a reset, or another device on the same IP |
| "last seen 14:02" on the tile | The printer is connected but has sent no status for a while (out of date). Record the firmware and report the deviation |
| The printer answered with something the app does not understand | The firmware deviates from the known protocol. Record the firmware and report the deviation |

## A new address

Only an administrator can change a printer's address (**Settings › Printers**, **Edit**); operators can change
everything else. A new address, or a new port, never keeps the stored access code or password and clears the stored
certificate: enter the code again in the same form. Without it the stored code is removed and the printer shows the
code as missing, so the code is never sent to whatever answers at the new address. The log records the change with
the old and the new address, never the code. An import from a table or a setup file (Settings › Backup) follows the
same rule and shows the new address and the removed code before saving. A setup file never carries the pinned
certificate.
