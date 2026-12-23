# Watchdog, notifications and how long history is kept

Built 2026-11-25; history periods 2026-12-09. Selected-printer actions are in [tiles-and-control.md](tiles-and-control.md).

## Watchdog

- **In the browser:** the status stream sends a heartbeat every 15 s. Without a sign of life for 45 s the tiles and counters turn grey, and the top says "No contact with the server since 14:32. The status below may be old." It clears by itself when the stream returns.
- **On the server:** `StatusManager._watchdog` records each round. `manager.health()` reports `ok: false` when the monitoring loop has not run for 30 s or its task has died, and the wall shows "Monitoring of the printers has stalled since …".
- **`/healthz`** answers 503 `{"status": "stalled"}` when monitoring has stalled; used by Docker and systemd. It also reports `starting`, the number of printers where a transfer or start is in progress.
- The wall reloads by itself when a new app version is running.

## Local notifications

- **Receivers:** one shared receiver and one per logged-in operator or administrator, both on Settings › Notifications (`/settings/notify`; the shared one for administrators only). Device access without a user has no receiver of its own. Notifications is a normal setting, always there in the Administration group of the Settings menu, after Add-ons (operator 2026-12-18; it was a feature from 1.0.16). Nothing is sent until a receiver is filled in and switched on. A farm that had the feature off had its receivers switched off once, at its first start with this version (`retire_notify_feature`, marked by `features.notify_retired`), so none started sending; one from before 1.0.16 had it on and keeps sending.
- **Events**, chosen per receiver: a new error that needs attention, job failed or cancelled, job finished, printer lost contact, the queue holds a printer, a printer put into or taken out of maintenance, and stock below its warn level ([stock.md](stock.md)). New receivers get the first two.
- **Formats:** generic JSON (`title`, `message`, `priority`, `printer`) for Home Assistant webhooks and Gotify `/message`, and ntfy JSON publishing. An optional key is sent as `Authorization: Bearer`.
- **Only inside the network:** the address must be localhost, a private IP or a local name (`.lan`, `.local`, `.home.arpa`, `.internal`, or no dot). The name is resolved before sending and stopped if it points outside. No credentials in the URL, no redirects. Address and key are encrypted like the printer secrets and never logged.
- **Flood protection:** the same event for the same printer at most once a minute; more than five alike in one round become one summary ("Printer lost contact: 23 printers").
- **A receiver that is down:** a message that gets no contact, no answer within 5 s or a server error (5xx) is tried again after 10 s and after 60 s, three tries in all; a refusal (a wrong key, a redirect, an address outside the network) is not. The tries are kept in memory only: at most 20 messages wait per receiver (the newest are kept, and the log says how many were dropped), and what still waits when the app stops is lost. The receiver is read again before every try, so a changed address is used at once; one that is switched off, removed or whose user is disabled gets nothing more, and saving a receiver drops what waited for it. "Save and test" answers at once, without new tries. Only the last failure is logged, with neither address nor key.
- **Clear errors:** "Save and test" sends a test, and the form shows the result ("sent, the receiver answered 200", "no contact with ntfy.lan", "the receiver rejected the key (401)", "no answer within 5 s").
- Stored in `settings` (`notify.shared`, `notify.user.<id>`). Notifications outside the local network are a network add-on in [roadmap.md](../roadmap.md).

Browser notifications per device (Attention, finished, failed or cancelled, maintenance) are set under Settings › General › This device.

## How long history is kept

Performance review 2026-12-09 (L3), periods chosen by the operator 2026-12-09. Some history grew without end: at
1000 printers about 50 000 job events a day. Each kind is kept for a number of days, and older entries are deleted
every night at 03:30, after the nightly backup at 03:00, in batches of 5 000 rows with a pause for the app between
them. The event log says how many were deleted. `app/domain/retention.py`; stored in `settings` as
`retention.<kind>`; carried by a backup like the other settings.

| Kind | Default | Set under |
|---|---|---|
| Events of ended jobs (`job_events` of jobs with an outcome; an open job keeps all its events) | 365 days | Settings › History |
| Who did what (`audit_log`, without sign-ins from outside) | 730 days; 90, 365, 730 or for ever | Settings › History |
| Sends to many printers (`operations` no job refers to any more) | 365 days | Settings › History |
| Stock movements (`stock_moves`; the levels are kept) | 730 days | Settings › History |
| Remote sign-ins (sign-ins and refused ones from outside the local network) | 90 days; 30, 90, 365 or 730 | Settings › Remote access, beside the list |

0 days keeps a kind for ever (not for the remote sign-ins). Who did what has a fixed list with nothing under 90
days, so a stolen administrator session cannot set it to a day and wipe the trail the next night; a shorter period
for any kind is written to the app's log (`retention_shortened`) and to who did what. The jobs themselves are always kept: they are the history
per file and per printer, and the status tiles no longer slow down as the table grows (the job picture is found by
the indexed `jobs.name_marker`, migration 50). The event log keeps its 90 days, the statistics and feedback their
own settings, as before. The first night after the update deletes what is already older than the defaults; the
backup made at 03:00 that night still has it.

## Verified

- Simulated: the periods, their limits and the nightly deletion per kind, the remote sign-ins apart from the local ones, open jobs keep their events, the fixed list for who did what and the log line when a period is shortened (`tests/test_retention.py`).
- Simulated: the wall turns grey after 45 s with the server stopped, `/healthz`, notifications to a real HTTP receiver on 127.0.0.1 in both formats.
- Open: pulling the power to the server with the wall on the TV, and the farm's own ntfy, Gotify or Home Assistant ([roadmap.md](../roadmap.md)).
