# Camera images and remote access

Chosen by the operator 2026-11-24. Built and simulated. Older design notes are in the Git history.

## Camera images

- Still images, not video, shown only on request: the **Camera** button in the printer panel, or the camera icon on the tile. The icon is there while the feature **Camera on the tiles** is on (Settings › Features; on in a new installation), and not on S, on full screen or when the printer has no connection. The panel always has the camera.
- The image is refreshed every 10 s while it is shown, and not while the tab is hidden. The server keeps each image for 9 s so that several screens share one fetch, and fetches from at most 6 printers at once.

| Model | Method |
|---|---|
| P1, A1 | TLS on port 6000: an 80-byte login packet (`bblp` and the access code), then frames with a 16-byte header and JPEG. The certificate is checked against the MQTT fingerprint |
| X1, P2S, H2 | RTSPS on port 322 with `ffmpeg` on the server. On H2, "LAN-only liveview" must be on; the app reads `ipcam.rtsp_url` and says so when it is `disable` |
| Prusa CORE One | No documented local access; no camera is shown |
| Simulator | A drawn image with name and time |

- Source: OpenBambuAPI `video.md` (documentation, GFDL); no code reused.
- Read-only production printers get no camera until it is tested physically, because an extra connection can disturb Bambu Handy and Studio.
- The access code is on the ffmpeg command line inside the server process and never logged. ffmpeg does not check the RTSPS certificate.

## Remote access

- Which VPN to use is decided later; the app's part is the same whichever is chosen. A remote user has the rights of their role, the same as on the local network.
- `PRINTFARM_REQUIRE_LOGIN=remote` requires login for everything not from local networks. `PRINTFARM_REMOTE_NETS` lists networks that always count as outside, also in private address space (a WireGuard net such as 10.99.0.0/24).
- Settings › Remote access (administrator) has a switch that rejects every request from outside at once. The page also shows the login mode, the networks and your own address.
- **Wrong passwords:** five wrong tries from one address wait a minute, as before. From outside, after 20 wrong passwords for one user name within 15 minutes, from all outside addresses together, that name waits until the 15 minutes have passed; Attention names it for administrators. Sign-ins on the local network never count towards that wait and are never stopped by it (1.0.16).
- **Remote sign-ins** (1.0.16) on the same page is a panel that folds. At the top it sums up the last 7 days, 30 days or all that is kept: refused first, then logged in and the number of users. Under it is one line per user (the name typed, for a refused one), those with refusals first and then the latest first; a line opens to that user's last 10 sign-ins with time, address and result, and **Show all** lists up to 500. **Download CSV** gives every sign-in in the period; a cell that a spreadsheet would run as a formula starts with an apostrophe, since the name typed on the login page is chosen by whoever typed it. The periods are whole days (UTC), and **All** is what is kept. The numbers come from sums the database keeps at every sign-in, per day and per user, and are read away from the rest of the app, so even hundreds of thousands of refused guesses stay quick (about 30 ms measured with 800 000). Sign-ins from before 1.0.16 are sorted once, at the first start, in batches. How long sign-ins are kept is chosen on the same page.
- **The proxy warning:** when every successful remote sign-in in the period (at least three) seems to come through one proxy or CDN, the panel says that the addresses listed may not be the visitors' own, and how to check and fix it ([operations/configuration.md, "Behind a CDN or a second proxy"](../operations/configuration.md#behind-a-cdn-or-a-second-proxy)). It counts a sign-in whose `CF-Connecting-IP`, `True-Client-IP`, `Fastly-Client-IP` or first `X-Forwarded-For` address differs from the address the app used, or at least three users from one `/16`. One shared network does not count when it is a private range, the carriers' shared range `100.64.0.0/10`, or a network in `PRINTFARM_REMOTE_NETS`: a VPN, an office or a mobile carrier puts many people behind one network without any proxy. A forwarded address is compared as an address, so a port or another way of writing the same IPv6 address is the same client. Refused sign-ins never count, so someone without a password cannot raise the warning or hide it (security review 2026-12-09). Only the header's name is stored, never what it says.
- Logins from outside, rejected logins and changes to the switch are logged.
- The printers must never be reachable from outside. That is secured in the network (firewall or VPN rules), not in the app.

## Verified

- Simulated: both parts.
- Verified on printer: camera over port 6000 on P1S (observed 2026-11-29, [checklist.md](../operations/checklist.md)).
- Open: RTSPS on P2S, H2S liveview, a local camera on CORE One, camera on read-only printers, and remote access once the VPN is chosen ([roadmap.md](../roadmap.md)).
