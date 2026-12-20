# Camera images and remote access

Chosen by the operator 2026-11-24. Built and simulated. Older design notes are in the Git history.

## Camera images

- Live view (MJPEG) where the printer has it, since 1.0.25: [camera-addon.md](camera-addon.md), "Live view". The rest of this section is about the still images.
- Still images, not video, shown only on request: the **Camera** button in the printer panel, or the camera icon on the tile. The icon is there while the feature **Camera on the tiles** is on (Settings › Features; on in a new installation), and not on S, on full screen or when the printer has no connection. The panel always has the camera.
- The image is refreshed every 10 s while it is shown, and not while the tab is hidden. The server keeps each image for 9 s so that several screens share one fetch, and fetches from at most 6 printers at once.

| Model | Method |
|---|---|
| P1, A1 | TLS on port 6000: an 80-byte login packet (`bblp` and the access code), then frames with a 16-byte header and JPEG. The certificate is checked against the MQTT fingerprint |
| X1, P2S, H2 | RTSPS on port 322 with `ffmpeg` on the server. On H2, "LAN-only liveview" must be on; the app reads `ipcam.rtsp_url` and says so when it is `disable` (P2S and H2S send `disable`, checked on the farm 2026-12-11). A P2S on firmware 01.02.00.00 also sets HMS 0500-0600-0002-0070 when it starts with liveview off; that code stays until a restart, so the app shows it only as a note in the panel |
| Prusa CORE One | No documented local access; no camera is shown |
| Simulator | A drawn image with name and time; for live view a fake camera (JPEG pictures that move, made by the app itself, `app/adapters/sim/fake_camera.py`) |

- Source: OpenBambuAPI `video.md` (documentation, GFDL); no code reused.
- Read-only production printers get no camera until it is tested physically, because an extra connection can disturb Bambu Handy and Studio.
- RTSPS goes through a small RTSP proxy in the app (since 1.0.21, a security fix): the app makes the TLS connection to port 322 and checks the printer's certificate against its stored fingerprint, as for MQTT and port 6000, and answers the printer's Digest or Basic challenge itself. ffmpeg reads a local address on 127.0.0.1 with a random token and never gets the access code, so the code is neither in a command line nor in a log. A printer with another certificate gets no request at all, and the camera box says the certificate does not match. The camera never stores a certificate itself: until printfarm has connected to the printer once (and stored its certificate then), the camera box says the certificate is not known yet, so whatever answers on port 322 can never change what the printer connection trusts. The P1/A1 camera on port 6000 does the same (since 1.0.21). That port 322 has the same certificate as MQTT is assumed and not yet checked on a printer.

## Remote access

- Which VPN to use is decided later; the app's part is the same whichever is chosen. A remote user has the rights of their role, the same as on the local network.
- Inside or outside is decided by the device's address only: every private address is the local network, a VPN's too (operator 2026-12-18). There is no VPN setting; `PRINTFARM_REMOTE_NETS` is ignored with one line in the log, and a range set on the page in 1.0.21 or earlier is deleted at start-up, with a line in the log.
- Settings › Remote access (administrator) asks two questions, both always shown, and the setup wizard, step 2, the same (operator 2026-12-18):
  - **Access from outside the local network:** **Off** (only devices on the local network can connect; those outside are refused, also when logged in) or **On** (users outside log in with their own account).
  - **On the local network:** **No login** (every device has full administrator access) or **Login required** (access depends on each user's role).

  | Access from outside | On the local network | Access from outside saved | Login mode |
  |---|---|---|---|
  | Off | No login | off | `off` |
  | Off | Login required | off | `all` |
  | On | No login | on | `remote` |
  | On | Login required | on | `all` |

  Under the questions, two lines show what that gives: **Local network** (No login, full access, in amber; or Login required, in green) and **Outside** (Blocked, in red; or Login required, in green). They follow the choice as it is made, and without JavaScript they show what is saved. A new installation is Off and No login. An answer missing or unknown saves nothing, and a page left open from before the update saves nothing and asks to look again. Access from outside is never saved with `off`, so a form made by hand cannot let those outside in without a login.
- **What it refuses:** anything that needs a login while there is no administrator; dropping the login on the local network without your password. A person connected from outside is asked before they shut themselves out. An update changes nothing that is stored; Off rejects every request from outside at once, also from people who are logged in.
- **What the app cannot know:** it goes by the device's address. The page shows yours and how it counts, and under **Which devices count as on the local network** the networks, the proxy setting and where the choice comes from. With Docker Desktop, or a tunnel without a forwarding header, everyone can look local ([configuration.md](../operations/configuration.md#behind-a-reverse-proxy)).
- **Wrong passwords:** five wrong tries from one address wait a minute, as before. From outside, after 20 wrong passwords for one user name within 15 minutes, from all outside addresses together, that name waits until the 15 minutes have passed; Attention names it for administrators. Sign-ins on the local network never count towards that wait and are never stopped by it (1.0.16).
- **Remote sign-ins** (1.0.16) on the same page is a panel that folds. At the top it sums up the last 7 days, 30 days or all that is kept: refused first, then logged in and the number of users. Under it is one line per user (the name typed, for a refused one), those with refusals first and then the latest first; a line opens to that user's last 10 sign-ins with time, address and result, and **Show all** lists up to 500. **Download CSV** gives every sign-in in the period; a cell that a spreadsheet would run as a formula starts with an apostrophe, since the name typed on the login page is chosen by whoever typed it. The periods are whole days (UTC), and **All** is what is kept. The numbers come from sums the database keeps at every sign-in, per day and per user, and are read away from the rest of the app, so even hundreds of thousands of refused guesses stay quick (about 30 ms measured with 800 000). Sign-ins from before 1.0.16 are sorted once, at the first start, in batches. How long sign-ins are kept is chosen on the same page.
- **The proxy warning:** when every successful remote sign-in in the period (at least three) seems to come through one proxy or CDN, the panel says that the addresses listed may not be the visitors' own, and how to check and fix it ([operations/configuration.md, "Behind a CDN or a second proxy"](../operations/configuration.md#behind-a-cdn-or-a-second-proxy)). It counts a sign-in whose `CF-Connecting-IP`, `True-Client-IP`, `Fastly-Client-IP` or first `X-Forwarded-For` address differs from the address the app used, or at least three users from one `/16`. One shared network does not count when it is a private range or the carriers' shared range `100.64.0.0/10`: a VPN, an office or a mobile carrier puts many people behind one network without any proxy. A forwarded address is compared as an address, so a port or another way of writing the same IPv6 address is the same client. Refused sign-ins never count, so someone without a password cannot raise the warning or hide it (security review 2026-12-09). Only the header's name is stored, never what it says.
- Logins from outside, rejected logins and changes to the switch are logged.
- The printers must never be reachable from outside. That is secured in the network (firewall or VPN rules), not in the app.

## Verified

- Simulated: both parts. The four combinations, every earlier state, the VPN settings ignored, restore and import: `tests/test_access_form.py`.
- Verified on printer: camera over port 6000 on P1S (observed 2026-11-29, [checklist.md](../operations/checklist.md)).
- ffmpeg is an add-on: Settings › Add-ons shows whether it is there and how to add it. Looked for in `PRINTFARM_FFMPEG`, then `/opt/addons/ffmpeg` (Docker), then on the path. Live view: [camera-addon.md](camera-addon.md).
- Open: RTSPS on P2S, H2S liveview, a local camera on CORE One, camera on read-only printers, and remote access once the VPN is chosen ([roadmap.md](../roadmap.md)).
