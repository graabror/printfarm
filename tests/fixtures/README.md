# Testeksempler

Filene i `bambu/` og `prusalink/` er **syntetiske**, laget ut fra dokumentasjonen. Filene i `bambu/real/` er **ekte opptak** (se under). Serienumre, tilgangskoder, adresser og passord er plassholdere. `tests/test_secrets.py` kontrollerer dette for alle filene, og `tests/test_real_captures.py` i tillegg IP som tall i de ekte opptakene.

Ekte opptak legges inn når de er anonymisert og godkjent av operatøren. Firmwareversjonen står i filnavnet, for eksempel `p1s_01.08.01.00_push_full.json`.

| Fil | Kilde | Status |
|---|---|---|
| `bambu/*.json` | Fellesskapets dokumentasjon (Bambuddy v1.3.2 som atferdsreferanse) | Simulert, ikke verifisert på skriver |
| `prusalink/*.json` | PrusaLink OpenAPI 1.0.0-draft | Simulert, ikke verifisert på skriver |
| `bambu/real/*.json` | Recordings 2026-11-23 with `scripts/capture_bambu.py` (read only) of the P2S test printer and the read-only P2S, the H2S test printer and the H2C test printer. One full status message and `get_version` per printer | Approved by the operator 2026-11-24. Anonymised, IP addresses as numbers removed. The expectations are confirmed against the screen |
| `bambu/real/h2c_01.01.05.00_*` (finish, printing, echoes, nozzle mapping, project file, hotend swap), `bambu/real/x1c_01.11.02.00_*` | Recordings 2026-12-11 of the H2C and X1C test printers (capture script and stand-alone control scripts): full status messages, `get_version`, the echoes of light, speed, pause, resume and stop, the H2C's `get_auto_nozzle_mapping` request and reply, four `project_file` starts with their echoes, and a hotend swap in the rack | Anonymised; checked by `tests/test_real_captures.py` and `tests/test_real_captures_h2c_x1c.py`. Approved by the operator as test samples 2026-12-11 |
| `bambu/real/x2d_01.02.00.00_*` (get_version, push_full, echoes) | Recordings 2026-12-11 of an X2D bound to a Bambu account, over a VPN (capture script and a stand-alone light test), idle after a print | Anonymised; checked by `tests/test_real_captures.py` and `tests/test_real_captures_x2d.py`. Approved by the operator as test samples 2026-12-11 |

## Oppgradering (`upgrade/`)

`upgrade/seed.py` er et oppdiktet oppsett med TEST-NET-adresser (192.0.2.0/24) og et plassholder-serienummer. `upgrade/test.key` er en testnøkkel som bare krypterer den oppdiktede tilgangskoden i eksempeldatabasen. `upgrade/schema-<n>.sqlite3` er eksempeldatabasen for hver utgitte skjemaversjon, laget med `python -m tests.fixtures.upgrade.seed`. `tests/test_upgrade.py` oppgraderer hver av dem, og hver eldre skjemaversjon, til dagens versjon.
