# Watchdog and local notifications

Built 2026-11-25 (step 5b of the final phase). The design history is in Git (`docs/design/drift-5b.md`). Selected-printer actions are in [tiles-and-control.md](tiles-and-control.md).

## Watchdog

- **In the browser:** the status stream sends a heartbeat every 15 s. Without a sign of life for 45 s the tiles and counters turn grey, and the top says "No contact with the server since 14:32. The status below may be old." It clears by itself when the stream returns.
- **On the server:** `StatusManager._watchdog` records each round. `manager.health()` reports `ok: false` when the monitoring loop has not run for 30 s or its task has died, and the wall shows "Monitoring of the printers has stalled since …".
- **`/healthz`** answers 503 `{"status": "stalled"}` when monitoring has stalled; used by Docker and systemd. It also reports `starting`, the number of printers where a transfer or start is in progress.
- The wall reloads by itself when a new app version is running.

## Local notifications

- **Receivers:** one shared receiver (Settings › Notifications) and one per logged-in operator or administrator ("My notifications" under Settings › General). Device access without a user has no receiver of its own.
- **Events**, chosen per receiver: a new error that needs attention, job failed or cancelled, job finished, printer lost contact, the queue holds a printer, and a printer put into or taken out of maintenance.
- **Formats:** generic JSON (`title`, `message`, `priority`, `printer`) for Home Assistant webhooks and Gotify `/message`, and ntfy JSON publishing. An optional key is sent as `Authorization: Bearer`.
- **Only inside the network:** the address must be localhost, a private IP or a local name (`.lan`, `.local`, `.home.arpa`, `.internal`, or no dot). The name is resolved before sending and stopped if it points outside. No credentials in the URL, no redirects. Address and key are encrypted like the printer secrets and never logged.
- **Flood protection:** the same event for the same printer at most once a minute; more than five alike in one round become one summary ("Printer lost contact: 23 printers").
- **Clear errors:** "Save and test" sends a test, and the form shows the result ("sent, the receiver answered 200", "no contact with ntfy.lan", "the receiver rejected the key (401)", "no answer within 5 s").
- Stored in `settings` (`notify.shared`, `notify.user.<id>`). Notifications outside the local network are a network add-on in [roadmap.md](../roadmap.md).

Browser notifications per device (Attention, finished, failed or cancelled, maintenance) are set under Settings › General › This device.

## Verified

- Simulated: the wall turns grey after 45 s with the server stopped, `/healthz`, notifications to a real HTTP receiver on 127.0.0.1 in both formats.
- Open: pulling the power to the server with the wall on the TV, and the farm's own ntfy, Gotify or Home Assistant ([roadmap.md](../roadmap.md)).
