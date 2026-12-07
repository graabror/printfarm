# Testeksempler

Filene i `bambu/` og `prusalink/` er **syntetiske**, laget ut fra dokumentasjonen. Filene i `bambu/real/` er **ekte opptak** (se under). Serienumre, tilgangskoder, adresser og passord er plassholdere. `tests/test_secrets.py` kontrollerer dette for alle filene, og `tests/test_real_captures.py` i tillegg IP som tall i de ekte opptakene.

Ekte opptak legges inn når de er anonymisert og godkjent av operatøren. Firmwareversjonen står i filnavnet, for eksempel `p1s_01.08.01.00_push_full.json`.

| Fil | Kilde | Status |
|---|---|---|
| `bambu/*.json` | Fellesskapets dokumentasjon (Bambuddy v1.3.2 som atferdsreferanse) | Simulert, ikke verifisert på skriver |
| `prusalink/*.json` | PrusaLink OpenAPI 1.0.0-draft | Simulert, ikke verifisert på skriver |
| `bambu/real/*.json` | Opptak 2026-11-23 med `scripts/capture_bambu.py` (bare lesing) av P2S 871 og 942, H2S 966 og H2C 893. Én full statusmelding og `get_version` per skriver | Godkjent av operatøren 2026-11-24. Anonymisert, IP som tall fjernet. Forventningene er bekreftet mot skjermen |

## Oppgradering (`upgrade/`)

`upgrade/seed.py` er et oppdiktet oppsett med TEST-NET-adresser (192.0.2.0/24) og et plassholder-serienummer. `upgrade/test.key` er en testnøkkel som bare krypterer den oppdiktede tilgangskoden i eksempeldatabasen. `upgrade/schema-<n>.sqlite3` er eksempeldatabasen for hver utgitte skjemaversjon, laget med `python -m tests.fixtures.upgrade.seed`. `tests/test_upgrade.py` oppgraderer hver av dem, og hver eldre skjemaversjon, til dagens versjon.
