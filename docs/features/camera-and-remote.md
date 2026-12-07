# Camera images and remote access

Chosen by the operator 2026-11-24. Built and simulated. The design history is in Git (`docs/design/fjerntilgang-kamera.md`).

## Camera images

- Still images, not video, shown only on request: the **Camera** button in the printer panel, or the camera icon on the tile (not on S, in wall view or when disconnected).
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
- Settings › Remote access (administrator) has a switch that rejects every request from outside at once. The page also shows the login mode, the networks, your own address and the latest 50 logins from outside, including rejected ones.
- Logins from outside, rejected logins and changes to the switch are logged.
- The printers must never be reachable from outside. That is secured in the network (firewall or VPN rules), not in the app.

## Verified

- Simulated: both parts.
- Verified on printer: camera over port 6000 on P1S (observed 2026-11-29, [checklist.md](../operations/checklist.md)).
- Open: RTSPS on P2S, H2S liveview, a local camera on CORE One, camera on read-only printers, and remote access once the VPN is chosen ([roadmap.md](../roadmap.md)).
