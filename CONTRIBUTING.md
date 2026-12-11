# Contributing to printfarm

Thank you for wanting to help. printfarm runs real machines that get hot and move by themselves, so the bar for a change is that it is safe first and useful second. This page says how to set up, what a change must have, and what we will not take.

## Before you start

- **A bug:** open an issue with what you did, what you expected and what happened, the printfarm version (Settings › About and setup) and the printer model and firmware. Take out addresses, serial numbers and access codes first.
- **A new function or a change in behaviour:** open an issue before you write code. Changes to how a print is started, queued or stopped are discussed first, always.
- **A security problem:** do not open an issue. See [SECURITY.md](SECURITY.md).

Issues are read and answered in the same way as the other feedback we get.

## Set up

You need Python 3.9 or newer. No printer is needed: the app runs against simulated printers by default.

```bash
./scripts/start-sim.sh
```

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

The README has the rest: the first administrator, the demo with 96 simulated printers and the settings.

To look at another branch on screen without leaving this folder, write the path of its Git worktree to
`data/sim-tree.txt` and run `./scripts/start-sim-tree.sh`: the demo simulator from that tree, on port 8040
(`printfarm-sim-tree` in `.claude/launch.json`). A new tree starts on fresh data.

Working with Claude or another coding agent? [CLAUDE.md](CLAUDE.md) gives it these rules in short form.

## What a change must have

1. **Tests that fail without it.** Everything is tested against the simulator and the fake protocol servers in `tests/fakes/`. A change that can only be tried on a real printer says so, and is listed under "Hands-on tests at the end" in [docs/roadmap.md](docs/roadmap.md).
2. **Its documents in the same commit.** The table "When this changes, update that" in [docs/release-checklist.md](docs/release-checklist.md) says which. The tests check much of it. What a user will notice goes in a changelog fragment, `changelog.d/<branch>.md`, not in `CHANGELOG.md` itself: [changelog.d/README.md](changelog.d/README.md) shows the form.
3. **English**, in the app, the code, the comments, the commit messages and the documents, with the words in [docs/glossary.md](docs/glossary.md). A new text in the app goes in `en.json`; Norwegian (`nb.json`) and Ukrainian (`uk.json`) are filled in by a translation round before a release (until then the app shows the English), and the release check stops a release with a text missing there. You are welcome to add them yourself. Translated guides (`docs/uk/`) are kept up to date in rounds, not with each change: see "Translated documents" in [docs/release-checklist.md](docs/release-checklist.md#translated-documents).
4. **Simulated and physically verified on separate lines** in what you report. "Works in the simulator" and "printed on a P1S with firmware x" are different claims.
5. **The whole test run green**, with the one command above.

## Rules that do not bend

They are in [docs/requirements.md](docs/requirements.md) and [docs/features/queue-and-start.md](docs/features/queue-and-start.md). The short version:

- Missing data is shown as unknown, never guessed.
- A confirmed transfer is not a confirmed start. On an unresolved start the app stops and reconciles against the printer's status; it never sends the start again by itself.
- Everything works without the internet: start-up, login and everything the browser loads. Nothing is fetched from another host, and nothing is sent out unless an administrator has turned that on.
- Printer addresses, serial numbers, access codes and keys never go into Git, logs, test data or issues.
- The printers are reached through their documented local interfaces. We write our own code; do not copy source from other projects without clearing the licence first.
- Times are shown with the 24-hour clock.

## Pull requests

This repository holds each release; the work between releases is done on a development branch that is not published here.

- Open the pull request against `main`.
- It is not merged on GitHub. A maintainer takes your change into the development branch with you as co-author (`Co-authored-by:` in the commit), and it gets the same review as our own changes: the code, security, and a look on screen.
- It comes out in the next release, and the pull request is closed with a link to that release.
- One change per pull request. A commit message says what changed and why, in plain English.

## Licence

printfarm is licensed under the AGPL-3.0 ([LICENSE](LICENSE)). By contributing you agree that your contribution is under the same licence, and you confirm that you have the right to give it.
