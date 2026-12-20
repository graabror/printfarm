# Camera add-on: ffmpeg, and live view from the printer cameras

**Status: the first part is built (2026-12-16); live view is built and simulated (2026-12-20), see "Live view, as built" below.** Built: ffmpeg for still pictures, chosen in `printfarm-install-linux.sh` and the stick maker for Mac, Linux and Windows, `--add camera`, Settings › Add-ons and `PRINTFARM_FFMPEG`. Not built: a line for the Docker installation from ghcr.io (by hand until then: [docker.md](../operations/docker.md), "The camera add-on"), `Suggests: ffmpeg` in the `.deb`, the link in the camera box, and the parts of "Live view" listed as not built under "Live view, as built". The build is BtbN's LGPL build of ffmpeg 9.1 (operator 2026-12-16), locked in `packaging/docker/ffmpeg.lock`; it replaces the GPL example below. Today's camera is described in [camera-and-remote.md](camera-and-remote.md).

## Why ffmpeg is an add-on

X1, H2 and P2S cameras send video (H.264 over RTSPS). The app needs the program ffmpeg to turn that into a picture a browser shows. printfarm does not ship ffmpeg, and asks the administrator to add it, because:

- **Our own rule.** printfarm ships no third-party program or package inside what it delivers ([CLAUDE.md](../../CLAUDE.md)). ffmpeg is a large program with its own release cycle and security fixes; whoever installs it keeps it up to date, as with any other program on the server.
- **Licence duties.** ffmpeg is LGPL, and the builds that decode most video are GPL. Whoever passes it on must include the licence texts, offer the exact source code for as long as they pass it on, and keep GPL parts out of anything shipped under other terms. When the server fetches ffmpeg over the network, from its build source or as Linux's own package, it gets it straight from that source and printfarm passes nothing on. On a USB stick, ffmpeg goes with its licence text and a file that says where its source code is, as OrcaSlicer does today with `SOURCE-CODE.txt`; the stick carries no source code (operator 2026-12-11: «At folk deler en usb får være greit»).
- **Video patents.** H.264 is covered by patents. Whether a licence is needed depends on where and how it is used; the question stays with whoever installs ffmpeg, as for every other server or PC that plays video. printfarm does not pass the codec on.
- **Size.** ffmpeg is about 80 MB (the single-file build) or more with Linux's own package and what it needs. A farm with only P1 and A1 printers never needs it: their cameras send still pictures (JPEG on port 6000), which work without ffmpeg.

## How it is added

| Installation | How | Who does it |
|---|---|---|
| `.deb` | The package says `Suggests: ffmpeg`, so apt alone does not install it (operator 2026-12-11: only as an add-on). `printfarm-deb-installer.sh` has no add-ons (operator 2026-12-11: one installer per platform), so Settings › Add-ons shows the line `sudo apt install ffmpeg`. `apt remove ffmpeg` takes it away | The administrator |
| Docker (from a file or a USB stick) | An add-on under **Settings › Add-ons**, beside automatic slicing, with the line to run on the server: `sudo sh printfarm-install-linux.sh --add camera`. It fetches one ffmpeg file for the server's processor from that build's own release page, checks it against a checksum in printfarm's lock file (`packaging/docker/ffmpeg.lock`, the same idea as `slicer.lock`), and puts it in `addons/ffmpeg` next to `compose.yaml`. The build source, chosen when this is built, must publish its sources and licence (for example one of the static Linux builds the FFmpeg project lists, GPL); the lock names it. Without internet the file is put there by hand, or comes from a USB stick made by `printfarm-stick` with the camera add-on | The administrator, once |
| Docker from ghcr.io | The same `--add camera` line for `install-docker.sh` | The administrator, once |
| A professional | `PRINTFARM_FFMPEG` points to any ffmpeg (their own build, a distribution's, a newer one). The app checks that it runs and reports its version | Their choice |

### Chosen when printfarm is installed

The camera add-on is chosen during the installation, the same way as automatic slicing (operator 2026-12-11), so that a farm that has no internet afterwards still has it. What is chosen is fetched during the installation, or comes from the USB stick.

- **The installer** (`printfarm-install-linux.sh`) has it among the recommended add-ons, which one Enter accepts, and asks about it alone, with `y` or `n`, after "Let me choose" (operator 2026-12-16).

  - **Default: with**, when a person answers or the stick carries ffmpeg. The installer cannot know which printers the farm will have, and a farm without internet cannot add it later without a USB stick. 80 MB costs little next to that.
  - **Without a person and without an answer, nothing is fetched** (operator 2026-12-11): an unattended installation fetches no ffmpeg from the internet unless it is told to, in line with "nothing from the internet by default". The summary says "Camera add-on: not chosen (no answer given; add `--with camera`)".
  - The installer takes the ffmpeg file for the machine's processor from the stick if it is there. Otherwise it fetches the file from its source and checks it against `ffmpeg.lock`. The file goes in `addons/ffmpeg`.
  - **The simple way (`.deb`):** `printfarm-deb-installer.sh` asks nothing about it. With network, `sudo apt install ffmpeg` adds it (Linux's own package, kept up to date by Linux's updates). Without network, a professional can point `PRINTFARM_FFMPEG` in `/etc/printfarm/printfarm.env` at an ffmpeg file brought by hand.
  - If the fetch or the check fails, the installation goes on without the add-on and says so at the end, with the line that adds it later. The camera add-on never stops an installation.
  - The summary at the end has one line: "Camera add-on: installed (ffmpeg <version>)", "not chosen" or "could not be fetched: <reason>".
- **The USB stick** (`printfarm-stick`) asks the same question when it is made, as its third add-on after automatic slicing and the full OrcaSlicer, with the same default. With yes it fetches the ffmpeg file for each processor it brings (amd64, arm64), checks each against `ffmpeg.lock`, and puts it in `third-party/ffmpeg/<arch>/`. Next to the file go ffmpeg's licence text and `SOURCE-CODE.txt` with the version, the checksum and where the source code is, as for OrcaSlicer. It adds about 80 MB per processor, and the size it reports includes that.
- **On the stick, the installer** asks the question above in either case. When the stick has no ffmpeg it is fetched as the other add-ons are, listed on "Ready to install" first; with `--offline` it says "Camera add-on: not on this USB stick; it can be added later".
- **Without a person at the keyboard:**
  - `--with camera` or `--without camera` on the installer, or `PRINTFARM_INSTALL_CAMERA=yes|no` (in the style of `PRINTFARM_INSTALL_SLICER`);
  - `PRINTFARM_STICK_CAMERA=yes|no` for the stick (in the style of `PRINTFARM_STICK_SLICER`);
  - left out on the installer: nothing is fetched from the network. A stick that carries ffmpeg is used (it was chosen when the stick was made), and the summary says which;
  - left out on the stick maker: the default, with, since the stick is made by a person who chose to make it.
- **Afterwards:** `--add camera` stays, for a farm that said no, and Settings › Add-ons shows the line.
- **`--check`** says whether it would add the camera add-on and from where (the stick or the network), and changes nothing.

### Where it lives, and what the app shows

- In Docker, `compose.yaml` always mounts the folder `./addons` read-only at `/opt/addons`. An empty folder is fine, and a folder is mounted rather than a file, because Docker makes a folder where a missing file was named. The app looks for `PRINTFARM_FFMPEG`, then `/opt/addons/ffmpeg`, then `ffmpeg` on the path.
- **Settings › Add-ons** shows the camera add-on as Installed (with the ffmpeg version) or Not installed, with the line for this way of installing, as it does for the slicer.
- **The camera box** says what is missing instead of today's "The server is missing ffmpeg": "The camera picture from this model needs the camera add-on. An administrator adds it under Settings › Add-ons." An administrator gets the link.
- Nothing is fetched by the app itself. The installer fetches only when the line is run.
- **Keeping it up to date.** On a `.deb` server, Linux's own updates keep ffmpeg current. In Docker the pinned file is renewed only when printfarm bumps `ffmpeg.lock`, so the lock is checked on every release (a line in [release-checklist.md](../release-checklist.md)), and Settings › Add-ons shows the ffmpeg version and its date. A professional who wants security fixes sooner points `PRINTFARM_FFMPEG` at the distribution's ffmpeg or their own.

## Live view

### Which printers

| Model | Camera | Live view needs |
|---|---|---|
| X1C, X1E, H2S, H2C, H2D, P2S | H.264 over RTSPS, port 322 | The camera add-on, and "LAN-only liveview" on at the printer |
| P1S, P1P, A1, A1 mini | A JPEG picture stream over port 6000 | Nothing extra: the app passes the pictures on as they come (a few per second; to be measured) |
| X2D | Not known yet | Waits for the X2D tests |
| Prusa | None documented on the network | Not offered |

### How it reaches the browser: MJPEG over HTTP

The browser gets the live view as MJPEG over plain HTTP (`multipart/x-mixed-replace`): a stream of JPEG pictures that an ordinary `<img>` shows. Chosen because:

- It works in every browser, phones and the wall display included, with no player, no plugin and no script library.
- It needs no change to the Content Security Policy. `img-src 'self'` already allows it, and no WebSocket, `media-src`, `blob:` or worker is added.
- It goes through the app's own login and the same address and port, so reverse proxies and remote access work as they do for pages.
- Rejected:
  - **HLS** needs a script player in most browsers other than Safari (a third-party library), writes segment files, and lags 3–10 s.
  - **WebRTC** needs a signalling channel, UDP ports and ICE, and a library on both sides. That is a lot to set up and secure for a view on the farm's own network.
  - **Passing H.264 on unchanged** (fMP4 with Media Source Extensions) costs the least CPU, but needs a player script and does not play on every phone. It is kept as a later step if the CPU cost below turns out too high.
- The cost: ffmpeg decodes the video and encodes JPEG. To keep that down, the stream is scaled to at most 1280 pixels wide at 5 pictures per second (both settings).
- **Bandwidth:** about 0.5–0.75 MB/s per viewer at 1280 px and 5 pictures per second. ffmpeg is shared, but each viewer gets its own copy. Over remote sign-ins and on phones the view is smaller and slower (640 px at 2 pictures per second), which is measured too.
- **Browser connections:** each live view holds one HTTP/1.1 connection open. Browsers allow about six per address across all tabs, and the app's live updates already take one. So:
  - one session gets at most 2 live views at once (a setting), which also stops one viewer from taking every slot on the farm;
  - one camera per window, never several in one view (operator 2026-12-11), so each window is one connection;
  - closing the panel or the camera window clears the picture's address, so the browser closes the connection;
  - behind a reverse proxy with HTTP/2 the six-connection limit does not apply, as the operations guides say.

### One process per camera, only while someone watches

- One ffmpeg process per printer camera, shared by everyone watching that printer. The printer sees one connection however many people watch. That matters, because Bambu printers accept only a few camera connections, and Bambu Handy and Studio use them too.
- The process starts when the first viewer opens the live view and stops 15 s after the last one leaves.
- A live view stops by itself after 5 minutes and offers "Keep watching", so a forgotten tab or a wall display does not hold a stream all day.
- A printer that drops the stream is retried at most every 10 s, as the stills are today.
- **The access code never leaves the app, and goes only to the right printer.** ffmpeg does not talk to the printer itself:
  - The app runs a small RTSP proxy for each live camera, on a local Unix socket (or 127.0.0.1 where a socket is not possible).
  - The app makes the TLS connection to the printer on port 322 and checks the printer's certificate against the fingerprint stored at the first connection, the same check as for MQTT and port 6000.
  - The app adds the RTSP `Authorization` itself. The code travels inside the RTSP requests, so a plain TCP relay would not be enough.
  - ffmpeg reads plain `rtsp://` from the proxy, with no code in its address or command line.
- This fixes two problems today's stills have too, and the stills move to the same proxy:
  - the RTSPS stills do not check the certificate today, so the code goes to whatever answers on that address on the network;
  - the code is in ffmpeg's command line, which other users on the machine can read in the process list (in Docker the host's users see the container's processes).
- The stills move to the proxy first, as a security fix of its own (operator 2026-12-11), and live view uses the same proxy. From then on the code never appears in `/proc`.
- Extra hardening on top, not instead: the `hidepid=invisible` mount option for `/proc` on the host, which the operations guides name (`ProtectProc=` in a systemd unit was planned here, but it only limits what the unit itself sees).

### CPU, and how many at once

Estimates, to be measured before building (see the test plan):

| Server | One stream (1080p H.264 in at the camera's 15–30 pictures/s, 1280 px at 5 pictures/s out) | Default limit |
|---|---|---|
| A VM with 2–4 modern x86 cores | about 15–30 % of one core | 4 live views at once (6 since the measurement) |
| Raspberry Pi 4 (hardware decoding, `h264_v4l2m2m`) | to be measured; in software about 60–100 % of one core | 1 live view at once (2 since the measurement) |
| Raspberry Pi 5 (no hardware H.264 decoding) | in software, less than a Pi 4 in software | 1 live view at once (2 since the measurement) |
| P1/A1 picture stream (no ffmpeg) | under 2 % of a core | counted in the same limit |

- Decoding follows what the camera sends (15–30 pictures per second), not the 5 the browser gets, so the input decides the cost.
- A cheaper "low" mode decodes only the key frames (`-skip_frame nokey`): about one picture every second or two, at a fraction of the CPU. It is measured as an option for the Pi.

- The limit is a setting (`PRINTFARM_CAMERA_STREAMS`, and on the camera add-on's row under Settings › Add-ons). When it is reached, the next viewer gets the still picture, refreshed every 10 s as today, with the line "Live view is busy (6 of 6); showing a still picture."
- Stills on the tiles and in the panel do not count against the limit.
- Live view never runs for a read-only printer, as stills do not today.

### Who may watch

- Everyone who may see the camera stills today: every logged-in user, viewers included, also over remote sign-ins (operator 2026-12-11).
- With login off, the network is the only access control, as for the rest of the app.

### No internet

- The stream goes from the printer to the server to the browser, all on the farm's network. Nothing is sent to or fetched from the internet.
- The add-on is fetched once, by the line the administrator runs, or brought on a USB stick.

### Live view, as built (2026-12-20)

- `GET /api/printers/<id>/live` gives the MJPEG stream (`multipart/x-mixed-replace`), `…/live/state` says whether it can be given and, if not, why, without opening one. Both need a login as for the stills. `app/live_view.py` keeps one feed per camera, shared by its viewers.
- The printer panel's camera has **Live** and **Open in window**; the tile's camera icon opens the still picture with the same **Live** and **Open in window** (operator 2026-12-20: live only as a further step once the picture is open, never on the tile itself). The window is `/printers/<id>/camera` (`camera_window.html`, `camera_window.js`), with the printer's name, state and progress on top (`/api/printers/<id>/brief`). The picture itself is `camview.js`, shared by both.
- The live view has an `<img>` of its own laid over the still picture, made new for every start, so the still stays in sight until the stream's first picture; taking it away closes the connection. A tab hidden for more than 10 s closes its stream and starts it again when it is shown.
- The limit: `PRINTFARM_CAMERA_STREAMS`, else the number saved on the add-on's row (Settings › Add-ons), else 6, or 2 on a Raspberry Pi (operator 2026-12-20; found in `/proc/cpuinfo`, which Docker does not hide). 0 turns live view off. 2 per signed-in person; with login off only the limit for the server holds, since every device behind one NAT, proxy or Docker Desktop has the same address (Kvalitet 2, 2026-12-20). `LiveService.refusal` decides for the stream and for `/live/state` alike. Refused views get the still picture with the reason. A camera already live costs nothing more, and one lingering after its last viewer gives way when another camera needs its place.
- X1, H2, P2S: ffmpeg through the RTSP proxy (`live_args` in `app/ffmpeg.py`: 1280 px, 5 pictures/s, `mpjpeg` out, read by its sizes). P1/A1: the port 6000 pictures as they come, at most 5 a second, no ffmpeg; the panel says "not tried on a printer yet" for them until a P1S has been tried (decision 7).
- The simulator: a fake camera (`app/adapters/sim/fake_camera.py`) that draws JPEG pictures itself (every 8 × 8 block one colour, so no image library is needed): a bed, a part that grows with the print, a moving head, "SIM" and the time.
- **Measured** with `scripts/measure_live_view.py` and the pinned LGPL ffmpeg 9.1 (2026-12-20). The first rows come from a synthetic clip: 1080p H.264 at 30 pictures/s and 4 Mbit/s, a test pattern with noise all over, made with libopenh264 (the LGPL builds have no libx264) and read at the camera's pace. "Baseline" is the encoder's default, Constrained Baseline with CAVLC; "High" asks for the High profile with CABAC, closer to what a camera sends, and costs about a fifth more to decode. **The "Camera" rows come from a real camera:** 60 s of a P2S's own stream while it printed, recorded as it came (no transcode, 1080p H.264 High at 30 pictures/s and 2.0 Mbit/s), measured with `--input` and deleted afterwards (operator's go-ahead, 2026-12-20). Per cent of one core per stream at 1280 px and 5/s:

  | Machine | Clip | 1 stream | 4 streams, each (whole machine) | 640 px at 2/s | Key frames only |
  |---|---|---|---|---|---|
  | Pi 5, 4 cores | **Camera (P2S)** | 29 % | 37 % (37 %) | 21–30 % | 37–38 % (speed 0.97) |
  | A VM, 4 vCPU x86_64 (QEMU) | **Camera (P2S)** | 7 % | 8 % (8 %) | 5–6 % | 9–10 % (speed 0.97) |
  | Pi 5, 4 cores | High | 32 % | 32 % (32 %) | 26–32 % | 29 % |
  | Pi 5, 4 cores | Baseline | 25–28 % | 25 % (25 %) | 19–23 % | 28 % |
  | A VM, 4 vCPU x86_64 (QEMU) | High | 9 % | 9 % (9 %) | 7–8 % | 7 % |
  | A VM, 4 vCPU x86_64 (QEMU) | Baseline | 6 % | 7 % (7 %) | 5 % | 6–7 % |
  | A VM, 8 vCPU x86_64 (QEMU), in the app container | Baseline | 7 % | 8 % (4 %) | – | 8 % |
  | Mac, Apple M6, in Docker Desktop | High | 27 % | 23 % (8 %) | 18–21 % | – |
  | Mac, Apple M6, in Docker Desktop | Baseline | 22 % | 19 % (6 %) | 11 % | 15 % |

  Every run of the full and the smaller view kept up (speed 1.00–1.02); the key-frames-only runs on the camera's stream did not quite (0.97). The camera's own stream costs about what the synthetic High clip does, a little more with 4 at once on a Pi 5 (37 % of the machine), so the synthetic numbers held. The Mac's figures are high next to the others, most likely from Docker Desktop's own virtual machine. All of them are far below the estimates in the table above. Not measured: a Pi 4, and the H2 and X1 cameras. From these the operator set the defaults to **6 on a VM or PC and 2 on a Raspberry Pi** (2026-12-20). The key-frames mode saves nothing and is not built.
- **The smaller view** for remote sign-ins and phones: 640 px at 2 pictures/s. The server gives it to every sign-in from outside the local network; the page asks for it (`small=1`) on a screen narrower than 700 px. A camera watched only by small views is read small (less CPU and less to send); once someone watches it full size it is read full size (the stream starts again, after the small one has closed its camera connection) until the stream stops, and the small views get no more than 2 pictures a second of it.
- **Width and pace are settings:** `PRINTFARM_CAMERA_LIVE_SIZE` (default `1280x5`) and `PRINTFARM_CAMERA_SMALL_SIZE` (default `640x2`), written `<width>x<pictures a second>`, width 320–1920 and pace 0.5–15; a wrong value is logged once and the default used. The camera add-on's row shows both (docs/operations/configuration.md).
- **The operations guides** ([docker.md](../operations/docker.md) and [deb.md](../operations/deb.md), "Live view") say: HTTP/2 towards the browsers behind a reverse proxy, no response buffering, and `hidepid=invisible` for `/proc` on the host to hide even the token from other users. `ProtectProc=` in `printfarm.service`, planned above, is not used: it limits what the service sees, not who sees the service (found 2026-12-20).
- **Not built yet:** a live view in the full-screen camera box (stills there, as decided for tiles and the wall).
- **Tried on a printer (2026-12-20):** the P2S path, on one P2S of the farm while it printed (firmware with LAN-only liveview on). The adapter's `camera_live` with the RTSP proxy and the pinned ffmpeg, run on its own from a script, not yet through the app and a browser: the first picture after 1.8 s, then 5.0 pictures/s for 20 s, 1280 × 720, about 100 KB each, sharp.
- **Tried through the app and a browser (2026-12-20, the same P2S, the operator's go-ahead):** a throwaway app with only that printer in an empty database, beside the farm's own. Live in the panel, from the tile's camera picture and in the camera window: 1280 × 720 at 5 pictures/s (61 in 12 s with the start), ffmpeg's command line with the proxy's address and no code. Found there: **Live pressed while the still picture was still being fetched gave the stream no picture.** Fixed: one connection to a camera at a time (`CameraService.lock`, held by a still fetch and by live view until its first picture), and a still asked for while the camera is live is the newest live picture. Tried again after the fix: live after about 4 s when pressed half a second after the picture opened.
- **Several viewers at once (2026-12-20, the same P2S, idle, the operator's go-ahead):** 5 streams for 25 s, 3 full size and 2 small, through the throwaway app: one ffmpeg and one camera connection for all of them; each full view got 114 pictures (5 a second), each small one 39 (about 1.7 a second, under its 2); the app container used about 20 % CPU.
- **An H2C (2026-12-20, while it printed, the operator's go-ahead):** through the throwaway app, 115 pictures in 25 s (about 5 a second), 1280 × 822 (the H2 camera's own shape), about 150 KB each; the app container used about 24 % CPU. An H2S tried first rejected the login (the access code in our own printer list was out of date); live view then said "The camera is not answering". Fixed the same day: when the printer has rejected the access code (its connection is "Login rejected"), and when the camera answers the code with a 401, the still and live view say "Login rejected: the printer refused the access code. Correct it under Edit printer." (`camera.err.auth`, as port 6000 already did).
- **Not tried on a printer yet:** an X1, and P1/A1 (port 6000): the P1S we tried did not answer on the network, and the farm has no other (the operator left it for now). The panel keeps saying "not tried on a printer yet" for P1/A1.

## What stays, and what is new

| | Today | With the add-on |
|---|---|---|
| Camera icon on the tile | A still picture, refreshed every 10 s while open | The still picture as before, with a **Live** button in it (no live picture on the tile itself or on the wall display) |
| Printer panel | The **Camera** button shows a still picture | Still picture first, with a **Live** button that switches to live view |
| Camera window | – | **Open in window** on the still picture (in the panel and from the tile's camera icon): the printer's camera in a window of its own, live where the printer has it |
| X1, H2, P2S | "The server is missing ffmpeg" | Stills and live view; without the add-on, the camera box names it |
| P1, A1 | Stills | Stills and live view, without the add-on |

## Decided (operator 2026-12-11)

1. **Who may watch live:** all logged-in users, as stills today, including over remote sign-ins.
2. **The limit:** 4 at once on a VM and 1 on a Pi as defaults. It stays a setting, and Kvalitet's measurement confirms the numbers before they are fixed. Raised to 6 and 2 after the measurements (operator 2026-12-20, "Live view, as built").
3. **The `.deb`:** `Suggests: ffmpeg`. It is installed only when the add-on line is run (`sudo apt install ffmpeg`), as in Docker.
4. **The RTSP proxy, stills first** ("Ja, rett det først", after the certificate finding): the stills' part is built now, as its own security fix for 1.0.21, on its own branch. It checks the printer's certificate as for MQTT and port 6000, and keeps the code out of ffmpeg's command line. Live view later uses the same proxy. `ProtectProc` and `hidepid` are extra hardening only.
5. **Chosen at installation**, like the slicer: the installer and the USB stick ask, and what is chosen is fetched during the installation so the farm works without internet afterwards. `--add camera` stays for later. The default answer is "with" when a person answers; an unattended installation without an answer fetches nothing. The stick carries the ffmpeg file with its licence text and where its source is, not the source itself (operator 2026-12-11, which replaces the earlier «Legg kildekoden på pinnen»).

6. **One camera at a time, in a window of its own** ("Jeg tror ikke vi skal ha flere kameraviews oppe, men man skal kunne åpne et kamera en og en"; then "Eget nettleservindu"): no grid of cameras. The existing still picture gets an **Open in window** button.
   - It opens a browser window of its own for that printer (`window.open` with a small popup size, named per printer, so a second click brings the same window forward instead of opening another).
   - The window can be dragged anywhere, to another screen too, and maximized and minimized by the computer like any other window.
   - It shows the live view where the printer has it, otherwise the still picture refreshed every 10 s. The printer's name, state and progress are on top.
   - On a phone it opens as a new tab.
   - Each window is one live view, counted in the limits above (2 per session, 6 or 2 for the server).
   - When the live view stops after 5 minutes, the window shows the still picture and "Keep watching".
   - The window is an ordinary page of the app (`/printers/<id>/camera`), so the login, the roles and the CSP are the same as for the rest.
7. **P1/A1 live view from the start** ("Med en gang"): the port 6000 picture stream is offered from the first version, without the add-on, marked as not yet tried on a printer until it has been. The first try, with the operator's go-ahead on a P1S, checks the pictures per second and that Bambu Handy still works beside it.

## Open questions for the operator

None now.

## Test plan

- **Unit and web tests (simulated):**
  - one process shared by several viewers;
  - the stop 15 s after the last one leaves, and the 5-minute stop;
  - the limit and the fall-back to stills;
  - roles;
  - no access code in any response, log line or page, and none in `/proc/<pid>/cmdline` of any ffmpeg process;
  - the RTSP proxy refuses a printer whose certificate is not the stored one, and ffmpeg never gets the code;
  - at most 2 live views per session, and closing the panel or the camera window clears the picture's address;
  - **Open in window**: one window per printer (a second click brings it forward), the window page needs a login like any other, and on a narrow screen it opens as a tab;
  - the camera box text with and without ffmpeg;
  - Add-ons showing Installed and Not installed;
  - `PRINTFARM_FFMPEG`;
  - the read-only mount in compose;
  - the installer's `--add camera` with a wrong checksum refused;
  - the installer's question, both answers, `--with camera`, `--without camera` and `PRINTFARM_INSTALL_CAMERA`, and with a failed fetch (the installation goes on and says so);
  - with no keyboard and no answer: nothing fetched from the network, and the summary says so;
  - the `.deb` with `apt install ffmpeg`, and with `PRINTFARM_FFMPEG` pointing at a file;
  - `printfarm-stick` with yes and no, the files and licence texts it carries, each file checked against `ffmpeg.lock` (a wrong checksum stops the stick), and the size it reports.
- **CSP:** a test that the live view needs no change to `CSP` and loads no script from elsewhere.
- **Performance, by Kvalitet:**
  - CPU and memory per stream on a small x86 VM and on a Pi 4 and a Pi 5, at 1, 2, 4 and the limit +1 viewers, with and without hardware decoding and the key-frame "low" mode;
  - kB/s per viewer at the normal and the small size;
  - the app's event-loop lag with N viewers;
  - the effect on the app's response time with 1000 simulated printers and 4 live views (the standing perf check, with the thresholds in its baseline);
  - the numbers replace the estimates above before the defaults are fixed.
- **On printers (each with the operator's go-ahead):**
  - P2S with LAN-only liveview on, then off (expect the 0070 note and the liveview-off text, not a broken picture);
  - X1C or H2 if one is free;
  - P1S picture stream rate;
  - two viewers and Bambu Handy at the same time (does the printer refuse the third connection?).
- **Docker:** the add-on line on a test install, without internet with the file brought by hand, and removed again (stills fall back to the camera box text).
