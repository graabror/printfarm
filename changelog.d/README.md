# Changelog fragments

Each branch writes what it changes in a file of its own here, not in `CHANGELOG.md`, so two branches never
edit the same lines. The file is named after the branch, without `claude/` or `feature/`:
`changelog.d/tile-slate-tint.md`.

```markdown
- **What a user notices, in the user's words.** More about it.
- Another line, if there is one.

Simulated: what was tried in the simulator, and with which tests.
Physically verified: nothing yet.
```

- At least one line beginning with `- `, written for the changelog section as it will be read in the app
  ("What's new"). A line beginning with two spaces goes on under the line before it.
- One `Simulated:` line and at most one `Physically verified:` line, each on one line. Without the second it
  is "nothing yet".
- A change a user does not notice (a test, a script for maintainers) needs no fragment.

`scripts/changelog.py check` checks every fragment (`scripts/release_check.py` and the test run do too). When a
version is released, `scripts/changelog.py fold <version>` puts them into its section of `CHANGELOG.md` in the
order they were committed, with one combined `Simulated:` line and one `Physically verified:` line, and deletes them.
