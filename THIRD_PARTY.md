# Third-party software

printfarm itself is licensed under the GNU Affero General Public License, version 3 ([LICENSE](LICENSE)).

This file lists what printfarm is built with and what its packages carry. The licences are taken from each project's own package information on 2026-12-07. It is a list for orientation and not legal advice; the licence texts that come with each project are what counts.

## In the app (the `.deb`, the USB installer and the Docker image)

Python packages, with the versions locked in `requirements.txt`:

| Package | Version | Licence |
|---|---|---|
| fastapi | 0.128.8 | MIT |
| starlette | 0.49.3 | BSD-3-Clause |
| pydantic | 2.13.5 | MIT |
| pydantic_core | 2.46.5 | MIT |
| uvicorn | 0.39.0 | BSD-3-Clause |
| Jinja2 | 3.1.6 | BSD-3-Clause |
| MarkupSafe | 3.0.4 | BSD-3-Clause |
| anyio | 4.12.1 | MIT |
| annotated-doc | 0.0.5 | MIT |
| annotated-types | 0.7.0 | MIT |
| typing-inspection | 0.4.2 | MIT |
| typing_extensions | 4.16.0 | PSF-2.0 |
| click | 8.1.8 | BSD-3-Clause |
| h11 | 0.16.0 | MIT |
| idna | 3.20 | BSD-3-Clause |
| exceptiongroup | 1.3.2 | MIT |
| cryptography | 50.0.2 | Apache-2.0 OR BSD-3-Clause |
| cffi | 2.0.0 | MIT |
| reportlab | 5.1.3 | BSD-3-Clause (quality record reports) |
| pillow | 13.0.0 | MIT-CMU (images in reportlab) |
| charset-normalizer | 3.5.3 | MIT (a dependency of reportlab) |
| pycparser | 2.23 | BSD-3-Clause |
| argon2-cffi | 25.1.0 | MIT |
| argon2-cffi-bindings | 25.1.0 | MIT |
| python-multipart | 0.0.20 | Apache-2.0 |
| httpx | 0.28.1 | BSD-3-Clause |
| httpcore | 1.0.9 | BSD-3-Clause |
| certifi | 2026.11.20 | MPL-2.0 |

Also in the packages:

| What | Licence | Where |
|---|---|---|
| Python 3.12 (python-build-standalone), with the libraries it is built with (OpenSSL, SQLite, zlib and others) | PSF-2.0 for Python; each library has its own licence, listed by the python-build-standalone project | `/opt/printfarm/python`; the release is locked in `packaging/deb/python.lock` |
| html2canvas 1.4.1 | MIT | `app/web/static/vendor/` (the screenshot for a feedback report) |
| Debian 12 (slim) base image | Debian's packages, each with its own licence | The Docker image only; locked by digest in `packaging/docker/base.lock` |

The browser loads nothing from other hosts: no fonts, scripts or styles from the network. The QR codes on the stock labels are drawn by printfarm's own encoder (`app/qr.py`, written for printfarm, AGPL-3.0 like the rest), not by a package or a web service.

Fonts for the quality report: DejaVu Sans, Sans Bold and Sans Mono (Bitstream Vera licence with the DejaVu changes in the public domain). The app uses the system's copy (`fonts-dejavu-core`); an installation may put the three files in `fonts/` next to the program.

## The slicer image (`printfarm-slicer`, optional, delivered separately)

| What | Licence | Note |
|---|---|---|
| OrcaSlicer 2.5.2 | AGPL-3.0 | Unchanged from the official AppImage. The source for exactly that version is delivered next to the image ([docs/design/licence-slicing.md](docs/design/licence-slicing.md)) |
| Ubuntu 24.04 base image and system libraries (GTK 3, WebKitGTK, Mesa and others) | Each package has its own licence | Locked in `packaging/docker/slicer.lock` |
| The Python packages of the slicer service | As above | `packaging/docker/slicer-requirements.txt` |

## Not part of printfarm, only named

These are fetched by the user from their makers. printfarm does not distribute them.

| What | Licence | How it is used |
|---|---|---|
| Docker Engine and its packages | Apache-2.0 | The USB installer can install them from Docker's own package source, or from a stick the build tool filled from that source |
| `iptables` and `nftables` from Debian | GPL-2.0 | The build tool can fetch them from Debian for a machine without a network |
| The `lscr.io/linuxserver/orcaslicer` image (the full OrcaSlicer in the browser) | The packaging is GPL-3.0; OrcaSlicer inside is AGPL-3.0 | An optional Compose profile. Docker fetches it from its source, or the build tool does to a stick |

## Printers

Bambu Lab and Prusa are named only to say which printers printfarm talks to. printfarm is not affiliated with them. It is written against the printers' documented local interfaces.

## For development only

`requirements-dev.txt` (pytest and its plugins) is used to run the tests and is not in any package.
