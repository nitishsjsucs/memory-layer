# Build notes for the `next` branch

A working document for everyone (people and agents) building on `next`. Read it before changing anything.
`README.md`, `docs/architecture.md`, `docs/control-api.md` and `docs/demo-runbook.md` describe the product as it is.

## What Memory Layer is for

Turn how someone works into the most useful context for their AI agents, with consent. A capture service records
screen text, audio transcripts and input on the owner's Mac. `memoryd` keeps its own masked index of that, and is the
only door agents get: an MCP server where every read passes the owner's policy or consent, is cut down to the agent's
scope, and leaves a receipt. Memory Layer's own agents map the owner's recurring work into a verified catalog.

## The five promises

Every change is judged against these. If a change cannot keep one, stop and report it; do not ship a weaker version.

1. **Masked and in scope.** Nothing reaches an agent (or a model) unmasked or outside its grant. This covers every
   string: text, window titles, URLs, speaker names, and anything a model wrote from them.
2. **Receipted.** Every release of memory-derived content leaves one receipt that lists what was released (references
   and sizes, never the text). This includes reads by Memory Layer's own agents and anything sent to a model.
3. **Forgettable.** Forget removes a time range from every store, down to the bytes on disk. Every store that holds
   memory-derived content registers in `memoryd/stores.py`; an unregistered store is a bug.
4. **Excluded means never stored.** Excluded apps and sites never enter any store, and a new exclusion purges what
   is already there, including anything derived from it.
5. **The owner decides.** Nothing is installed into an agent's folder, scheduled, automated, or shared wider without
   the owner pressing a button that says so. Pixels (screenshots, frames) are shown to the owner only and never go to
   an agent or a model, because images cannot be masked.

## Rules

- **Names.** The capture service is built from a third-party project. Its name must never appear in anything in this
  repository: code, comments, identifiers, file names, test data, docs, UI text, commit messages. Call it "the capture
  service". The enterprise vendor that inspired the product goal is not named or copied either.
- **No personal data** in code, fixtures, tests or commits. Sample data is the invented company Orbit
  (`fixtures/work_week.json`).
- **Never start `claude`.** `memoryd workflows run` and `record`, and any code path that launches Claude Code, spend
  the owner's paid login. Tests use scripted drivers and recorded outputs. Design every model call so a test can
  replace it.
- **Ports.** 7341 (the owner's real memoryd), 7342 and 5173 (the shared sandbox) are taken. If you need a live server,
  use the port your brief gives you, with a temporary `--home`, and stop it when done.
- **Your working copy** is the git worktree your brief names. Work only there. Commit to your own branch when your
  work passes; never push, never touch `main`, `next` or another builder's branch or folder.
- **Stay in your lane.** Your brief lists the files you own. If you need a change in a file you do not own, make the
  smallest additive change you can and list it in your report under "Outside my files".
- Keep the style of the file you are in. Python: type hints, small functions, docstrings that say why. Comments
  explain reasons and promises, not what the next line does.

## Shared building blocks (use these; do not write a second one)

| Module | Use it for |
|---|---|
| `memoryd/files.py` | Every file outside SQLite: `write_atomic`, `write_json`, `read_json` (with backup fallback), `secure_dir`. Private modes and crash safety come with it. |
| `memoryd/stores.py` | Register every store that holds memory-derived content: `rt.stores.register(name, holds=..., paths=..., forget=..., reconcile=...)` in `build_runtime`. Forget and purges then reach it. |
| `memoryd/events.py` | Tell the console something changed: `rt.events.publish(kind, **ids)`. Signals only, never content. New kinds are added in that file. |
| `memoryd/redact.py` | The only masking code. |
| `memoryd/receipts.py` / `memoryd/ledger.py` | The only way to write a receipt. |

Built on `next` (both were planned here first; use them, do not write a second one):

| Module | Use it for |
|---|---|
| `memoryd/tools/` | The one registry of MCP tools (name, arguments, who may call it, gate handler, activity label). The MCP server, the stdio bridge, the sandbox demo and replay all read it. `tests/test_readme.py` keeps the README's tool list equal to it. |
| `memoryd/routines/` | The one runner for Memory Layer's own agents (a routine file: prompt, client id, purpose, tool allowlist, schedule), the board with its one start check (`Routines.check`: pass `via="<feature>"` from a feature's own code) and one model slot, and `ask`, the one helper for a single structured model call (it writes the receipt first). |

Behaviour every change must keep (each has tests):

- **The policy file.** An unknown key at any level is an error. While the file is missing, unreadable or invalid,
  memoryd is locked rather than failing (`PolicySource` in `memoryd/runtime.py`): agents are refused with
  `policy_invalid`, ingest moves nothing, routines do not start, routes that would act answer a typed `423`. A route
  you add that acts must refuse while locked; one that describes shows the last valid file as not in force.
- **Logging.** `--log-level` governs every logger, third-party ones included. At `warning` the log holds the start
  line, the upgrade line (`memoryd: upgraded the index (N moments masked, M chunk labels rebuilt, file rewritten)`),
  and warnings and errors. A child process's output pipe is always read (`memoryd/demo.py`, `routines/process.py`): an
  unread pipe fills and blocks the writer inside its next log call.
- **Sample runs say how they were made.** Every replayable fixture has `made: "recorded"` (a real model run) or
  `"by_hand"`; the console and the guided demo say "recorded" only for the first.

## Conventions

- **Control API** (`memoryd/control.py`): JSON, `snake_case` request fields, errors as `{"error": "..."}` with a
  4xx status, sandbox-only routes under `/v1/demo/`. Document every new route in `docs/control-api.md`.
- **Console** (`console/`): React, Tailwind, shadcn/ui. Loading, empty and error states for every panel. Keyboard
  reachable, with accessible names and pressed/selected states. No text under 12 px. Copy states only what the code
  guarantees, in plain words. Screens lay out by container queries (`@3xl/main:`), and a grid with container-query
  columns always gets a base column rule (`grid-cols-1`), so the narrowest width has a defined layout too.
- **Guided demo** (`console/src/tour/`): a step's `run` does the real thing through the same API the screen's buttons
  call, and says in the panel what the tour pressed for the presenter. Change a step, then run
  `node console/scripts/tour-check.mjs all` against a sandbox (docs/demo-runbook.md) and update the run sheet's table.
- **Tests** (`tests/`): every promise a change touches gets a test that would fail if the promise broke. Prefer one
  test that checks the bytes or the receipt over three that check return values.
- **Docs**: when behaviour changes, change the doc in the same commit.

## Before you report back

Run all of these in your worktree and include the last lines of output in your report:

```bash
uv sync && uv run pytest -q
pnpm --dir console install && pnpm --dir console build     # only if you touched console/
grep -rniE "<the third-party project's name>" --exclude-dir=node_modules --exclude-dir=.venv --exclude-dir=.git . | wc -l   # must print 0; your brief gives the name
```

## Report format

1. What you built, as a short list tied to the items in your brief (done, partly done, not done, and why).
2. Decisions you made that the brief did not settle.
3. "Outside my files": every change in a file you do not own.
4. What you verified and how (commands and results), and what you could not verify.
5. Anything that weakens or risks one of the five promises, even slightly.
6. Your branch name and last commit.
