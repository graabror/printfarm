# printfarm: working rules for Claude and other coding agents

printfarm runs real 3D printers that get hot and move by themselves. Safe first, useful second.

## Read first

- [CONTRIBUTING.md](CONTRIBUTING.md): set-up, what a change must have, and the rules that do not bend. They apply to you.
- [docs/requirements.md](docs/requirements.md): what the app must do. [docs/direction.md](docs/direction.md): how the
  maintainer wants it to feel and how we work. [docs/roadmap.md](docs/roadmap.md): what is open.
- [docs/glossary.md](docs/glossary.md): the words to use, in the app and in the documents.

## Commands

```bash
./scripts/start-sim.sh                                  # the app against simulated printers
.venv/bin/python -m pytest -q -p no:cacheprovider       # every test; must be green
.venv/bin/python scripts/release_check.py               # before anything is merged to main
```

Shared permissions are in `.claude/settings.json`: tests, checks and local commits run without asking; push,
tag, releases and a `--no-ff` merge (how `main` changes) are not prompted for, so they happen only when a
maintainer asks for them (see "How to work here"); `git reset --hard` asks; a remote shell asks unless a maintainer has
allowed that machine in their own `.claude/settings.local.json`; force-push, skipping the git hooks and reading
`secrets/` are refused.

## How to work here

- Do what the request asks, and no more. Changes to how a print is started, queued or stopped, and anything a
  user or tester reported, are proposed first: summarise, propose, wait for an OK, then code.
- Simulator by default. Never connect to, send to or start a real printer unless the person you work for says
  so, for that printer, in this session.
- Every change carries its documents in the same commit: the table "When this changes, update that" in
  [docs/release-checklist.md](docs/release-checklist.md); the changelog lines go in a fragment, `changelog.d/<branch>.md`
  ([changelog.d/README.md](changelog.d/README.md)), never straight into `CHANGELOG.md`. Every new text in the app is in `en.json`; Norwegian
  and Ukrainian are filled in by the translation round before a release, and the release check refuses a release
  with a text missing there.
- Someone with little technical knowledge must manage with the defaults; a professional must find how to
  change them. A new setting has a default that works, and a place in the app or in
  [docs/operations/configuration.md](docs/operations/configuration.md) that explains it.
- English in the code, comments, commit messages, documents and the app's default texts.
- Report what you checked and how: the test command and its result, and simulated and physically verified on
  separate lines. Say plainly what you did not check.
- Work on `dev` or a branch from it. Merge to `main`, tag, push, publish or install only when a maintainer asks.

## Never

- Printer addresses, serial numbers, access codes, keys or passwords in Git, logs, test data, issues or chat.
- A photo of a person, or a third-party image or package, inside what printfarm ships.
- Anything fetched from or sent to the internet by default; the app works without it.
- Times with a 12-hour clock.

## A maintainer's own set-up

A maintainer may keep notes for their own installation in `CLAUDE.local.md` (not tracked). Read it when it is
there. Nothing from it goes into tracked files.
