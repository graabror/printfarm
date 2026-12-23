# Release checklist

The app, its guides and its installer must say the same thing at all times, and above all when a version goes out. This page is the routine that keeps them together. Claude follows it without being reminded; the operator can use it to see what was checked.

The principle behind it ([direction.md](direction.md)): **a person with little technical knowledge can install and use printfarm with the defaults, and a professional can adapt it.** Every change is checked from both sides. Does the default still work without reading anything? Is the way to change it written down?

## Who reads what

| Reader | Document | Must always be true |
|---|---|---|
| Someone who installs from a USB stick | `packaging/usb/guide.html` (on the stick), [operations/usb.md](operations/usb.md) for the helper | Every question the installer asks is in the guide, with the same words |
| Someone who uses the app | [user-guide.md](../app/web/help/user-guide.md) | Every page and button named there exists under that name |
| Someone who adapts the installation | [operations/configuration.md](operations/configuration.md), [operations/docker.md](operations/docker.md), [operations/deb.md](operations/deb.md), [operations/update.md](operations/update.md) | Every setting the code reads is listed, with the default the code has |
| Someone who wants to know exactly how a function behaves | [features/](features/) and [glossary.md](glossary.md) | Describes what the code does now. What was removed is said to be removed, with the date |
| Someone who reads Ukrainian | `docs/uk/` and `app/web/help/user-guide.uk.md` (see [Translated documents](#translated-documents)) | Says what the English it was translated from says; one that is behind is marked by `scripts/translations.py check` |
| Someone who decides whether to use it | `README.md`, `CHANGELOG.md`, [compat-matrix.md](compat-matrix.md), [release-1.0.md](release-1.0.md) | Version, what is new, and what is tested on real printers and what is only simulated |

Plans, test logs and beta reports are records. They are not rewritten when the app changes.

## When this changes, update that

Done in the same commit as the change, not afterwards.

| Change | Update |
|---|---|
| A page, button or menu name (`app/web/i18n/en.json`, templates) | `app/web/help/user-guide.md`; the feature document; `packaging/usb/guide.html` if it names it; `uk.json` in the translation round before the release |
| What a function does (start, queue, hold, files, stock …) | The feature document; `app/web/help/user-guide.md` if a user notices; `glossary.md` if a word changes meaning; a changelog fragment (`changelog.d/`) |
| Something is removed | Every document that names it (search for the name); unused texts in the language files; the feature document says "Removed" with the date |
| A setting (environment variable) is added, removed or gets a new default | `operations/configuration.md`; both `printfarm.env` examples (`packaging/docker/`, `packaging/deb/files/`); `docker.md` or `deb.md` when they show it |
| The Linux installers (`printfarm-install-linux.sh`, `printfarm-deb-installer.sh`) or the stick tool (a question, a default, a step) | `packaging/usb/guide.html`; `operations/usb.md`; `operations/install-linux.md` and `operations/install-usb.md` for the steps; `operations/deb.md` for the `.deb` installer; `operations/configuration.md` when a variable changes; both stick tools (`.sh` and `.ps1`) stay alike |
| `compose.yaml` or an image | `operations/docker.md`; `operations/ghcr.md` when it applies there too |
| What the slicer image is built from (`slicer/`, `build_slicer.py`, `slicer.lock`, `slicer-files/`, `slicer-requirements.txt`) | A new slicer version: `python3 scripts/slicer_version.py bump <version>` (`scripts/release_check.py` fails until it is done); `SLICER_MIN` in `app/domain/slicing.py` when the app needs the new slicer; the slicer version in the offline steps of `operations/docker.md` and Help (`tests/test_slicer_release.py` says where); a changelog fragment (`changelog.d/`) |
| A release: ffmpeg in `packaging/docker/ffmpeg.lock` | Look for security fixes in ffmpeg since the locked build. A new build: a month-end one from BtbN/FFmpeg-Builds (the daily ones are deleted), LGPL, both processors, with the checksum of the archive and of `bin/ffmpeg` inside it; then one camera picture with it |
| A new OrcaSlicer version in `slicer.lock` | The above, and `python3 tests/fixtures/make_orca_names.py <source>/resources/profiles` for the profile check |
| The update or backup format | `operations/update.md`; `features/updates.md` or `features/operations.md`; the user guide's "Keeping printfarm running" |
| A printer model or firmware is tested or changes status | `compat-matrix.md`; the hands-on list in `roadmap.md` |
| A status tile's layout or style (`tileHTML` in `wall.js`, the tile rules in `app.css`) | `docs/features/tiles-and-control.md`; on the status wall of the simulator, run `scripts/tile_fit.js` (paste it into the browser's console, then `await tileFit.sweep()`) in light and in dark: it must report `ok: true` (every size, mouse and touch, widths 1000–360 px, no line cut) |
| A new term | `glossary.md`, and the same word in the app, the guides and the code |
| A new page under Settings | The table in `app/web/help/user-guide.md`, section 9 |
| Who gets in (Settings › Remote access, the setup wizard's step 2, the installers' login question or default) | `operations/configuration.md` (Login and networks); `features/camera-and-remote.md`; the user guide, "Who can do what"; the README; the installers' last screen and `operations/usb.md`, `operations/deb.md`, `packaging/usb/guide.html` |
| A document that has a translation (`docs/uk/…`, `user-guide.uk.md`) | Nothing at once: the translation is behind until the next translation round. A heading added, removed or moved in `user-guide.md` makes Help show the English guide on a Ukrainian device until the translation has the same headings |
| The version number | `app/__init__.py`, `pyproject.toml`, the version line in `README.md`, a new section in `CHANGELOG.md` |

### The changelog

A branch does not edit `CHANGELOG.md`. It adds a fragment, `changelog.d/<branch>.md`, with its lines for the
version's section and one `Simulated:` and one `Physically verified:` line ([changelog.d/README.md](../changelog.d/README.md)
shows the form), so two branches never edit the same lines and a merge does not conflict on the changelog.
`scripts/changelog.py check` checks the fragments; the test run and the release check do too. At the release,
`scripts/changelog.py fold <version>` puts them into the section in the order they were committed, with one
combined Simulated line and one Physically verified line, and deletes them; the release check with `--release`
fails while a fragment is left. A change a user does not notice needs no fragment.

## What the tests check

These run with every test run, so a mismatch is found when it is made:

- **`tests/test_docs_consistency.py`:** every setting in the code is in `configuration.md` and the other way round; every "Settings › X" in the current documents is a page in the settings menu; every bold name in the user guide is a text the app has; the version is the same in the app, the package, the README and the changelog.
- **`tests/test_docs_links.py`:** every relative link points at a file that exists.
- **`tests/test_design.py`:** the design rules, the 24-hour clock, help texts of at most 140 characters, and every key in `uk.json` is also in `en.json`.

What no test can check is whether a text is easy to understand. That is the list for a person below.

### How the tests are kept

One command runs all of them, in under a minute: `.venv/bin/python -m pytest`. A single file or test: `.venv/bin/python -m pytest tests/test_usb.py -k address`.

- **A test says what the app does, not how the code is written.** It runs the code and looks at the result. A test that only searches the source for a line of text is kept for promises that cannot be run on the development machine (the installer's order of steps), and each of those has a trial in a container behind it. A promise only a browser can show (a script's behaviour, a rule in the style sheet) is one line in `BROWSER_ONLY` in `tests/test_design.py`, with the reason, not a test of its own.
- **A fault that is fixed gets a test that fails without the fix.** The test goes in the file of the feature (`test_projects_clearing.py`, `test_texts.py`), not in a file named after the review that found it.
- **No waiting.** A test that needs time to pass uses the fake clock (`clock` in `tests/conftest.py`) or sets the delay to zero. No test may take more than a few seconds; `--durations=10` shows the slowest.
- **One check, one place.** What holds for every file of a kind (every shell script parses, every text is used, every link resolves) is one test that finds the files itself, so a new file is covered without anyone remembering it.
- **A check that guards other checks has its own test** (`test_the_check_finds_a_dead_text…`), so a mistake in it cannot let everything through.
- **Nothing is left open.** Files, sockets and servers a test opens are closed by the test.
- **No network and no printer.** Tests that need real hardware are in "Hands-on tests at the end" in [roadmap.md](roadmap.md), not in the test run.

## Before every merge to main

One command runs the automatic part and prints the rest:

```bash
.venv/bin/python scripts/release_check.py
```

It checks that the working tree is clean, that `CHANGELOG.md` has a section for the version, that every fragment in `changelog.d/` has its form and that the changelog or a fragment changed when the code did, that no tracked file holds a private name or address (`scripts/check_private_names.py`; without a pattern file it passes with a note that nothing was checked), and that every test passes. It also points out when pages, the installer or the compose files changed and their documents did not, and which translated documents the English has moved past.

## Translated documents

The guides for users and operators can have a Ukrainian translation. It lies beside the English by a fixed
rule, and its first line names the English file and the commit it was translated from:

| English | Ukrainian |
|---|---|
| `README.md` | `docs/uk/README.md`, linked from the top of `README.md` |
| `docs/<path>.md` | `docs/uk/<path>.md` |
| `app/web/help/user-guide.md` | `app/web/help/user-guide.uk.md`: shown under Help on a device set to Ukrainian |

`scripts/translations.py` does the rest. `place` puts a translated file in its place with that first line,
and points its links at translations that exist (otherwise at the English); `relink` does the links again
when more translations have come; `check` lists the translations the English has moved past, and `diff` shows
what changed in the English since. A translation that is behind is not an error: it is brought up to date
in the next translation round, which takes only what changed. The guide under Help is shown in Ukrainian
only while its headings match the English one for one, because the links from each page go to a heading.

`tests/test_translations.py` checks that every translation is in its place with a first line naming an
English file that exists, that its links resolve (`test_docs_links.py`), and that a Ukrainian README is
linked from the English one.

## By a person, before every merge to main

- [ ] Read the diff of `dev` against `main` once more with the table "When this changes, update that" next to it
- [ ] Every new or changed text in the app: plain English, no direct translation, the glossary's words, and present in Ukrainian
- [ ] Every new function works with its default, without a setting having to be changed first
- [ ] Every new setting has a place in the app or in `configuration.md` that says what it does and what the default is
- [ ] The changelog section says what a user will notice, in the user's words, with simulated and physically verified on separate lines
- [ ] Trial installation against a copy of the VM's database (`scripts/trial_install.py`) when the database or the start-up changed
- [ ] After installing on the VM: the smoke test (`scripts/smoke_test.py`), and a look at the changed pages on a PC and on a phone

Merging, tagging, pushing and installing happen only when the operator asks ([direction.md](direction.md), "Branches and releases").

## Before a public release

Everything above, and:

- [ ] Read `README.md`, `app/web/help/user-guide.md` and `packaging/usb/guide.html` from the top as someone who has never seen printfarm. Follow the steps as written in the simulator; a step that needs knowledge the text does not give is an error in the text
- [ ] Walk through every page in the simulator with the user guide next to it, on a PC and on a phone (the design test)
- [ ] Install from the built packages the way the guides say: `printfarm-install-linux.sh` online and from a USB stick it made (option 2), `printfarm-deb-installer.sh`, and `docker compose` from the image file. The stick without a network
- [ ] Update from the previous public version with the signed package, and restore a backup from it
- [ ] The release page has the 20 files: `printfarm-install-linux.sh`, `printfarm-installer.sh` (the same file under its old name, kept so that old links and printed guides still work), `printfarm-deb-installer.sh`, `Printfarm-guide.pdf`, `printfarm-stick.sh`, `printfarm-stick.ps1`, `printfarm-stick-mac.zip`, `printfarm-stick-windows.zip`, `SHA256SUMS`, `SHA256SUMS.sig`, `SHA256SUMS.sshsig`, the four `printfarm-update-…` files, the two `.deb` with their `.sha256`, and `printfarm-docker-<version>.tar.gz` (the README and the guide link to the stick zips)
- [ ] `SHA256SUMS` on the release page is signed: `python3 packaging/release.py sign-sums upload/SHA256SUMS` made `SHA256SUMS.sig` and `SHA256SUMS.sshsig`, and `python3 packaging/release.py verify-sums upload/SHA256SUMS` says OK for every file
- [ ] `compat-matrix.md` and `release-1.0.md` say what is tested on real printers, what is assumed and what is read-only
- [ ] `THIRD_PARTY.md` matches the locked dependencies and the images; no third-party image is inside our packages
- [ ] No connection data, addresses of the operator's network or usage data in the repository, the packages or the examples
- [ ] The version has no `-rc` or `-beta`, the tag `v<version>` is on the merge commit on `main`, and the packages are built from that commit
- [ ] The release notes are the changelog section, and they name the known limits
- [ ] The `printfarm-update-….tar` files are attached to the GitHub release, and a release candidate is marked pre-release. An installation on the Stable and one on the Beta channel show what they should
- [ ] Nothing is uploaded to ghcr.io or any other registry before the operator says so
