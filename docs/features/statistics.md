# Statistics and read access for Claude

An administrator can switch Statistics off under Settings › Features ([tiles-and-control.md](tiles-and-control.md)). It is on by default.

## Statistics

Approved by the operator 2026-11-30. A page "Statistics" in the menu, 7 days by default, with 24 hours and 30 days.

- **Content:** key figures (prints, success rate, utilisation, cancelled), per model, problem printers, error types, utilisation per printer, and per file.
- **All prints count**, also those started from the screen, Bambu Studio or Bambuddy; the app sees them in the status changes. Each print is stored with its job name in `prints` (migration 29). Prints before 2026-11-30 were rebuilt once from the event log, without job names.
- **Outcome:** a print starts at PRINTING, PREPARING or PAUSED and ends at FINISHED, FAILED, STOPPED or IDLE. FINISHED is finished; an error code with severity "error" is FAILED; a stop without an error code is CANCELLED. Bambu's leftover code `0300_400C` is not an error. A print without contact stays open until the printer reports again.
- **Success rate** = finished / (finished + failed). Cancelled is its own number. **Failures per 100 h** = failed prints / printing hours × 100, shown from one printing hour.
- **Utilisation** from the event log, each period in one category: printing, error or pause, idle (connected), no contact. Time before the first known state does not count. Only the chosen period is read from the log; what each printer was doing when the period began is looked up once per printer.
- **Error types** are all codes with severity "error" in the period, with the same text as on the tiles.
- **Retention:** 90 days by default, 7–365 chosen by the administrator. Older rows are deleted daily. The administrator can delete all statistics (confirmed and logged).
- **Large farms:** the page counts in the database and reads on a connection of its own, as the Log page does, so building it does not hold up the Status page or the printers' updates. Measured 2026-12-07 with 800 000 log events and 132 000 prints: other pages no longer wait; the Log page went from 0.5 s to under 0.01 s on a Mac, the Statistics page for 7 days from 1.35 s to 0.96 s (all events were inside the period).

Key figures beyond this (availability, MTBF, cost, energy) are P3 in [roadmap.md](../roadmap.md).

## Read access for Claude (MCP)

- `tools/mcp_printfarm/` is a small MCP server over stdio, started by Claude Code from `.mcp.json`. It talks HTTP to a running app (local simulator or the VM) as a normal user and never connects to the printers, so the start safeguards apply unchanged.
- Read-only, and tests keep it so: the HTTP client can only send GET after login, the tool list has no changing tools, and answers are filtered against a fixed field list, so address, serial number, access code and connection details never pass.
- Tools: `health`, `list_printers`, `printer_temps`, `get_job`, `queue_activity`, `open_requests`. `printer_camera` exists but is off unless `"camera": true` is set for the target. Missing values are returned as unknown.
- Connection data is in `secrets/mcp.local.json` (outside Git), with the targets `local` and `vm`.

## Verified

- Simulated: `tests/test_stats.py`, `tests/test_mcp_printfarm.py`.
