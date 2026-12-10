# What printfarm is, and its fixed requirements

What printfarm sets out to be, and the requirements every change must keep. The direction and how the work is done: [direction.md](direction.md). What is open: [roadmap.md](roadmap.md). How the built features work: [features/](features/). How to contribute: [CONTRIBUTING.md](../CONTRIBUTING.md).

## What the app is

One web app connects directly to the printers over the local network. It runs on Linux (a PC or a Raspberry Pi), as a `.deb` package or with Docker, and with Docker Desktop on a Mac or a Windows PC. It shows status, progress, errors and last contact for the whole farm, keeps a file archive, sends files to printers through a queue and shows when a printer has actually started.

## Printers and integration

- **Bambu Lab:** the printer's own LAN Only and Developer Mode, MQTT over TLS for status and commands, FTPS for files. Bambuddy is a reference for transport, partial status messages and the file flow.
- **Prusa:** the built-in PrusaLink for status and files. Prusa Connect Local is the reference for which features a printer has.
- The long-term goal is all FFF models from both vendors. What is confirmed per model is in [compat-matrix.md](compat-matrix.md). Each result is marked **simulated**, **verified on printer** or **open**, and the relevant tests are run again after firmware changes.
- The code is written for this project against documented interfaces and approved, anonymised test samples. Licence terms are cleared before any source code is reused. [Bambuddy licence](https://github.com/maziggy/bambuddy/blob/v1.3.2/LICENSE) · [Prusa Connect Local licence](https://github.com/prusa3d/prusa-connect/blob/v0.1.0-beta.1/LICENSE) · [PrusaLink API](https://github.com/prusa3d/Prusa-Link-Web/blob/master/spec/openapi.yaml)

## Fixed requirements

- **Without WAN:** operation, start-up, login and browser assets work without internet. Images and packages are built on a connected machine and imported.
- **Status:** missing data is shown as unknown, and stale status is shown clearly. Errors from one printer never block the others.
- **Files:** a sliced file is checked against the printer's model, nozzle and material from the file's own metadata, not the file extension.
- **Starts:** transferred, start requested and print confirmed are separate states. A start needs fresh status, an available printer and no other start in progress on the same printer. If the answer is lost, the app stops and reconciles against the printer's status before anything new is sent. The safeguards around a start are in [features/queue-and-start.md](features/queue-and-start.md).
- **Security:** local users, printer secrets encrypted on the server, and connection data kept out of Git, logs and test data.
- **Operation:** a version-pinned image, Compose file, example configuration, checksums and a short guide for import, start-up, backup and restore ([operations/](operations/)).
