# Memory Layer

Memory Layer turns how you work into the most useful context for your AI agents, with your consent. A capture service
records what you see and hear on your Mac. `memoryd` keeps its own masked index of that memory and is the only way
agents (Claude Code, Cursor, Claude Desktop) reach it, over MCP: every read passes your policy or your consent, is cut
down to the agent's scope, and leaves a receipt. Memory Layer's own agents map the work you repeat into a catalog of
workflows checked against your memory, and the console is where you review, approve, pause, forget and audit.
Everything binds to 127.0.0.1. This repository is private.

## The five promises

Every change is judged against these ([docs/build-notes.md](docs/build-notes.md)):

1. **Masked and in scope.** Nothing reaches an agent or a model unmasked or outside its grant: text, window titles,
   URLs, speaker names, and anything a model wrote from them.
2. **Receipted.** Every release of memory-derived content leaves one receipt listing what was released (references
   and sizes, never the text), including reads by Memory Layer's own agents and anything sent to a model.
3. **Forgettable.** Forget removes a time range from every store, down to the bytes on disk.
4. **Excluded means never stored.** Excluded apps and sites never enter any store, and a new exclusion purges what is
   already there, including anything derived from it.
5. **The owner decides.** Nothing is installed, scheduled, automated or shared without your press on a button that
   says so. Screenshots are shown to you only, never to an agent or a model.

## Quick start: the sandbox and the guided demo

Everything here runs on sample data (a day and four earlier days of work at Orbit, an invented payments company) and
never touches your real data folder.

```bash
uv sync
pnpm --dir console install
uv run memoryd dev --open       # sample capture + sandbox memoryd (:7341, ~/.memorylayer-dev) + console, opens the tour
                                # (add --port 7342 if your real memoryd is on 7341)
uv run pytest -q                # the test suite; no test starts Claude Code
```

The guided demo is 26 steps in 18 chapters on the live sandbox, plus 9 use cases under "More"; the run sheet, with
timings and what is recorded or sample, is [docs/demo-runbook.md](docs/demo-runbook.md). Without a browser,
`uv run memoryd demo` runs the core story in a terminal on its own throwaway data. Console development:
[console/README.md](console/README.md).

## Run it on your Mac, with the capture service

Build and start the capture service first ([capture/README.md](capture/README.md)). Then:

```bash
export MEMORYLAYER_CAPTURE_URL=http://127.0.0.1:3030
export MEMORYLAYER_CAPTURE_KEY=<capture API key>   # the capture API must require a key
uv run memoryd doctor                               # capture keyed, policy valid, index and receipts, agent configs
uv run memoryd connect cursor --name Cursor         # prints the MCP config to paste; the token is shown once
uv run memoryd connect claude_desktop --install claude-desktop   # or write it for you (backs the file up first)
uv run memoryd serve                                # MCP at /mcp, console API at /v1, ingest every 10 s
uv run memoryd service install                      # or start memoryd and the capture service at login
```

Without the capture service, serve the sample day on the real contract:
`uv run memoryd fixture-capture --port 3030 --key <key>`.

**Updating.** Restarting memoryd on new code upgrades an older index by itself in well under a second (it masks stored
window titles, URLs and speakers as ingest now does, drops URL query values and fragments, and rewrites the file), and
then ingest catches up from where it stopped. The log says so in one line: `memoryd: upgraded the index (N moments
masked, M chunk labels rebuilt, file rewritten)`. memoryd reads `policy/policy.yaml` from the checkout unless
`<home>/policy.yaml` exists, and it re-reads the file when it changes, so changing the checkout under a running
memoryd changes its policy; restart memoryd after updating the code. An unknown key at any level of the policy file is
an error; while the file is invalid memoryd is locked (agents refused, nothing stored) until it is fixed
([docs/architecture.md](docs/architecture.md#when-the-policy-file-is-wrong)).

**Logs.** `memoryd serve --log-level` (default `info`) governs every logger. At `warning` the log holds the start
line, the upgrade line, and warnings and errors. `memoryd service install` writes logs to `~/.memorylayer/logs`.

| Command | What it does |
| --- | --- |
| `memoryd ingest` | one ingest pass now |
| `memoryd compact` | merge near-duplicate moments already in the index (the rule ingest applies) |
| `memoryd search "webhook"` | search your own memory (you are the owner; unscoped) |
| `memoryd lens cursor coding_help "webhook"` | what an agent would get, as a dry run with no receipt |
| `memoryd consent list` / `approve <id> --for 1h` / `deny <id>` / `revoke <id>` | answer agents' requests (`once`, `1h`, `today`, `7d`) |
| `memoryd forget --last 15m` (or `--from … --to …`) | delete a time range from every store and from the capture service, for good; a receipt records the range and counts. A running memoryd does it; only when none answers does the command do it itself |
| `memoryd pause [--minutes 15]` / `memoryd resume` | refuse every agent, stop ingest, and stop the capture service's recording |
| `memoryd receipts [--tail N] [--verify] [--export f.jsonl]` | read, verify or export the receipt chain |
| `memoryd workflows run\|stop\|status` | Memory Layer's workflow agents on a running memoryd (they use your Claude Code login) |
| `memoryd team …` | team spaces: your identity, members and pins, share, withdraw, scan, library, compare |
| `memoryd try cursor coding_help "webhook"` | make a sandbox agent ask the sandbox over MCP |
| `memoryd service install` / `uninstall` / `status` | start memoryd and the capture service at login (macOS LaunchAgents); `--dry-run` shows the files |
| `memoryd eval [--verifier]` | the evaluations (below) |
| `memoryd stats --seconds 30` | CPU and memory of memoryd and the capture service |
| `memoryd revoke <agent>` | revoke an agent's token |

Settings, all optional: `MEMORYLAYER_HOME` (data folder, default `~/.memorylayer`), `MEMORYLAYER_PORT` (default 7341),
`MEMORYLAYER_POLICY` (the policy file), `MEMORYLAYER_INGEST_INTERVAL` (default 10 s), `MEMORYLAYER_BACKFILL_HOURS`
(default 168), `MEMORYLAYER_NOTIFY` (a macOS notification on a consent request, default 1), `MEMORYLAYER_SEARCH=keyword`
(embeddings off), `MEMORYLAYER_RETRIEVAL=capture` (the Phase 0 post-filter baseline).

## How it fits together

The capture service records on your Mac and serves a keyed search API on loopback. memoryd's ingest pulls from it every
10 seconds, drops anything on the never-record list, masks keys and card numbers before storage, and writes moments into
its own index (`memory.sqlite`: chunks, FTS5 and local embeddings). Agents reach memory only through memoryd's MCP
server, where one admission path decides each call (token, policy, consent, pause), the grant is compiled into the SQL
query so out-of-scope moments never take part in ranking, one function releases each string (masked again, cut to the
grant's fields and budget), and a hash-chained receipt is written before the answer leaves. Memory Layer's own agents
are routines: headless Claude Code runs connected only to memoryd, under their own grants, through the same gate. You
drive all of it from the console over the Control API. The details, file by file:
[docs/architecture.md](docs/architecture.md).

```
capture service ──► ingest ──────────► memory.sqlite ──► gate ─────────────────► MCP /mcp ──► outside agents
  (records)         (exclude, mask)    (FTS5, vectors)   (admit, scope in SQL,             └─► Memory Layer's own
                                                          release, receipt)                    agents (routines)
                                                            │
console ◄── Control API /v1 ──► memoryd                   ledger.sqlite (receipts, consent, pause)
```

## What agents can call

The MCP tools are declared once, in `memoryd/tools/`; the server, the stdio bridge, replay and the sandbox all read that
registry, and `tests/test_readme.py` checks that this list matches it. Each call names a purpose; the answer is shaped
by the agent's grant or consent for that purpose.

- `get_context(task, purpose, time_range?)`: start here. The context a task needs in one call: the reviewed
  workflows that best match the task (the best one in full when it fits, otherwise an outline), related activity from
  the last 24 hours, the most relevant moments, and with a team grant what teammates published. One admission, one
  budget divided between the parts, one receipt with a breakdown by part.
- `search_memory(query, purpose, time_range?, limit?, start?, end?, app?)`: answer a question from memory.
- `recent_activity(purpose, time_range?, limit?, start?, end?, app?)`: "what was I just doing", oldest first; with
  `start`, a session read in full.
- `activity_summary(purpose, start?, end?, app?, q?, max_snippets?, max_snippet_chars?)`: where an interval's time
  went (apps, windows, sessions, key texts).
- `reconstruct_day(purpose, day?, limit?)`: one day as work sessions, each named by its workflow.
- `find_workflows(purpose, q?, limit?)`: the work the user repeats, shaped by the agent's access: in full, only the
  steps it could have read itself, or not at all.
- `get_workflow(purpose, workflow_id)`: one workflow in full: steps with verified quotes, timing, variations,
  bottlenecks, open questions and the owner's notes.
- `team_context(purpose, project?, q?, kinds?, member?, limit?)`: what teammates published for a project
  (decisions, statuses, handoffs, workflows, skills), only with a grant that allows team items.
- `my_access()`: what the agent holds and what it may request.
- `request_access(purpose, reason?)`: ask the user up front; the reason appears on the consent card as the agent's
  words.

Every other tool is listed only to one of Memory Layer's own agents (below); `/mcp` serves each caller the list for its
token, and a call to an unlisted tool is refused and receipted as `unknown_tool`. To add a tool or a `get_context`
part, see [docs/architecture.md](docs/architecture.md#the-tool-registry).

## Memory Layer's own agents

Each is a routine declared in `memoryd/routines/builtin/<id>/routine.md` and run as headless Claude Code by one runner
(`memoryd/routines/`), with its own client, purpose and tool list, one at a time. A model sees only what the routine's
tools return through the gate (masked, in scope, receipted) plus its prompt. All are off by default; the switches,
models and schedules are on the console's screens and in
[docs/control-api.md](docs/control-api.md#routines-memory-layers-own-agents).

| Routine | What it does | Model | What it sends to the model |
| --- | --- | --- | --- |
| `workflow-discover`, `-deepen`, `-review`, `-maintain` | map the work you repeat into the catalog; memoryd saves a workflow only when every quote is word for word in a moment that agent could read | Sonnet (the sample run was recorded with Opus) | what `activity_summary`, `recent_activity` and `search_memory` return under your `workflow_mapping` consent, and the shared drafts (`workflow_workspace`) |
| `assistant` | answers your questions in the assistant panel, one at a time; started only from a question there, after you switch it on | Sonnet | your question, up to 12 earlier messages, up to 42,000 characters of the open screen, and what its reads return (`refine_workflow` proposes edits you apply) |
| `automate` | proposes one read-only automation from your reviewed workflows; nothing is created until you approve it | Sonnet | your reviewed workflows and last week's activity through its reads, and `automation_workspace` |
| `skill-learner` | drafts one small skill when it sees the same method on two days; nothing is installed until you install it | Haiku | its reads of recent work, and the existing skills' names (`skill_inventory`, `skill_save`) |
| `team-learn` | from a comparison you open: at most three things to adopt from a teammate's workflow | Haiku | your workflow and the teammate's shared item (`team_item`, `team_suggest`) |
| `team-digest` | started by you for one project: drafts your status, every bullet citing checked moments | Haiku | your moments inside that project's scope (`project_moments`, `project_draft`) |

An automation you approve runs as a routine of its own, switched off until you switch it on, with its own client and
the access you approved. Two features send one structured question with no tools (`ask` in `memoryd/routines/runner.py`,
which writes the receipt before anything is sent): voice answers (Haiku: the masked transcript and the workflow's open
questions) and skill and guide drafts from a workflow (the workflow as you see it, and your "About your work" note).

## Teams

Teammates share reviewed workflows, skills and project notes through a folder every member can reach, signed by the
author and sealed for the members each one pinned; nothing leaves your Mac without a byte-for-byte preview and your
press. The Team screen compares one of your workflows with a teammate's version, and the Projects screen holds
teammates' decisions, statuses and handoffs for a project; agents read team content through `team_context` only with
a grant that allows it. There is no server and no monitoring. Design, threats and status: [docs/team.md](docs/team.md).

## Evaluations

- **Scope push-down** ([docs/eval/report.md](docs/eval/report.md), `memoryd eval`): 5 systems on 56 queries over a
  seeded synthetic corpus of 296 moments. Unscoped search and output masking alone violate scope on 49 of 56 queries
  and leak 123 canaries; post-filtering and push-down leak none. Push-down with hybrid search has recall@5 0.85
  against 0.49 for post-filtering, at a p50 of 3.4 ms against 26 ms.
- **The workflow verifier** ([docs/eval/verifier.md](docs/eval/verifier.md), `memoryd eval --verifier`): every quote and
  citation of the recorded run changed one way at a time. 860 mutated cases: 420 refused, 397 saved without the changed
  citation, 43 let through (all still true of the moment, so 0 misses); 167 unchanged controls, 0 false refusals.
- **Limits.** Both use a synthetic, template-written corpus of an invented company. A labelled corpus from real
  capture, larger scale and a usability study are still to do. The verifier checks that quotes are true, not that a
  workflow is correct or that a true quote sits under the right step.

## Repository layout

```
memoryd/            the daemon
  capture.py          the capture service's search client (the pinned contract)
  ingest.py           time cursors, exclusions re-checked, masking before storage, near-duplicate merge
  index.py            memory.sqlite: moments, chunks, FTS5, vectors; scoped and owner search; byte-level delete; upgrade
  scope.py            a grant → the SQL WHERE clause (and the Python oracle that checks it)
  retrieval.py        hybrid search over the index; the Phase 0 post-filter baseline
  gate.py             one admission path per call (Call), one release function (Release.entry), receipts
  receipts.py, ledger.py, consent.py, policy.py, redact.py, clients.py, own_agents.py
  stores.py           the store registry Forget runs through
  events.py           change signals for the console (never content)
  tools/              the MCP tool registry and every tool; the MCP server's per-caller list
  routines/           Memory Layer's own agents: declarations (builtin/), runner, process group, board, log
  workflows/          the workflow catalog, the evidence checks, variables, release by access, drafts
  assistant/          the owner's assistant panel's turns and conversations
  automate/           Automate my work: proposals, approved automations, their results
  skills/             skill learning: learned drafts, checks, install
  team/               team spaces: item format, members, library, projections, compare, projects, agents' runs
  control.py, console_views.py   the Control API (each feature adds its own routes)
  voice.py, frames.py, lens.py    voice answers, the owner-only frames, the lens
  server.py, bridge.py, runtime.py, cli.py, demo.py, doctor.py, connect.py, service.py, embed.py, files.py
  evaluation.py, verifier_eval.py   the two evaluations (docs/eval/)
policy/policy.yaml  ingest rules, purposes with consent scopes, standing grants
console/            the console: React + shadcn, Tauri 2 menu-bar shell, the guided demo (src/tour/)
capture/            build and run scripts for the capture service (its source stays out of git)
fixtures/           the sample day and week, the recorded workflow run, the hand-written sample runs
docs/               architecture, Control API, demo run sheet, team design, evaluations, build notes
tests/              pytest suite
```

## What is not done

- Evaluation on a labelled corpus from real capture, at larger scale, and a usability study.
- Team standards, the "adopted" signal and shared automations (team phase T2).
- A standalone signed `.app` (a release build of the Tauri shell has not been tried), Windows, and packaging.
- Anchoring the receipt chain's head outside this Mac: the chain shows edits, not a cut-off tail.
- Checking that a workflow is right, beyond its quotes being true: that is the owner's review.
