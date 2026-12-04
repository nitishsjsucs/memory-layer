# Memory Layer

Memory Layer turns how you work into the most useful context for your AI agents, with your consent. A capture service
records what you see and hear on your Mac. `memoryd` keeps its own masked index of that memory and is the only way
agents (Claude Code, Cursor, Claude Desktop) reach it, over MCP: every read passes your policy or your consent, is cut
down to the agent's scope, and leaves a receipt. Memory Layer's own agents map the work you repeat into a catalog of
workflows checked against your memory, and the console is where you review, approve, pause, forget and audit.
Everything binds to 127.0.0.1.

The CMPE 295A/B master's project "A Local-First Memory Layer for Contextual AI Agents", San Jose State University.
Advisor: Vijay Eranti. Team: Venkata Yashwanth Paladugu, Nitish Ratakonda and Shilpa Yelkur Ramakrishnaiah.

**Status.** A research prototype for macOS. A sandbox runs it on sample data (Orbit, an invented payments company)
without recording anything, and a guided demo walks through it without sending anything to a model. It is not
packaged: you run it from this checkout, and there is no signed app or installer. This repository is course work. It has
no licence: the code is published for reading and review, and no permission to reuse it is granted.

## Contents

- [Why](#why)
- [What it does](#what-it-does)
- [The five promises](#the-five-promises)
- [Quick start: the sandbox and the guided demo](#quick-start-the-sandbox-and-the-guided-demo)
- [Run it on your Mac, with the capture service](#run-it-on-your-mac-with-the-capture-service)
- [How it fits together](#how-it-fits-together)
- [What agents can call](#what-agents-can-call)
- [Memory Layer's own agents](#memory-layers-own-agents)
- [Teams](#teams)
- [Evaluations](#evaluations)
- [Documentation](#documentation)
- [Repository layout](#repository-layout)
- [What is not done](#what-is-not-done)

## Why

An AI agent knows only what is pasted into it. The context that would help it most is how you actually work: the
ticket you just read, the command that failed, what was decided on the call. Today you copy that in by hand, or the
agent goes without. Cloud memory services can collect it for you, but they move sensitive data (keys, customers'
details, private messages) off your device and give you little control over which agent sees what.

Memory Layer keeps that memory on your Mac, masked before it is stored. Each agent gets only what its purpose allows
and has to ask you for more, and every release leaves a receipt you can check. Its own agents turn the memory into
workflows you review, so an agent can follow the way you do a job.

## What it does

A tour of the console, the owner's window into memoryd. Every screenshot is from the sandbox: Orbit and everyone in it
are invented, and nothing was recorded from a real screen.

### Home

![Home: an agent asking for access, a workflow to review, the workflow agents' questions, what Claude Desktop and Cursor got today, and capture, memory and the workflow agents all working](docs/images/home.png)

What needs you (an agent waiting for access, a workflow to review, the workflow agents' questions), what each of your
agents got from your memory today, and whether capture, memory and the workflow agents are working. The panel at the
bottom left shows the policy version, the CPU and memory memoryd and the capture service use, and how many moments
were never stored.

### Memory

![Memory: a day's timeline by source, the list of moments, and a staging .env moment open with its key shown masked as API_KEY and its frame beside it](docs/images/memory.png)

Your own view of everything stored: the day's timeline by source, the moments, and one moment open. This one is a
staging `.env` file whose key was masked before it was stored (`STRIPE_WEBHOOK_SECRET=[API_KEY]`); the frame beside it
is a picture and cannot be masked, so it is shown to you only and never goes to an agent or a model. "See as" shows the
same memory through one agent's access, as a dry run.

### Workflows

![Workflows: the reviewed and shared workflow "Handle a customer refund request" with its trigger, outcome, evidence grade and steps, each step showing the quote it was checked against and the frames behind it](docs/images/workflows.png)

A workflow Memory Layer's workflow agents mapped from the sample week: when it starts and ends, the apps, an evidence
grade, and each step with the exact quote it was checked against and the frames behind it (shown to you only).
memoryd saved it only because every quote is word for word in a moment the agent could read, and an outside agent gets
it only after you mark it reviewed, shaped by that agent's own access. The check shows the quotes are true, not that
the steps are right: that is your review.

### Agents

![Agents, requests: Claude Desktop asks for Call prep with its reason; the card lists the sources, apps, sites, hidden windows, look-back, size limits, released fields and masking, with Allow once, 1 hour, Today and Deny](docs/images/agents.png)

An agent without access files a request with its reason, and you answer it here, never in the agent's chat. The card
lists exactly what the agent would get: sources, apps, sites, hidden windows, look-back, size limits, the fields
released and what is masked. "Preview what it would see" shows what that access would return before you allow it once,
for an hour or for today, or deny it.

### Receipts

![Receipts: receipt 43 open, Cursor's get_context under coding help, with 1 reference released, one email masked, 25 matches withheld by reason, the budget used and the hash chain](docs/images/receipts.png)

Every release of memory-derived content, to an agent or to a model, leaves one receipt, written before anything leaves.
This one is Cursor's `get_context` for a refund task under its coding-help grant: one reference released, one email
masked, 25 matches withheld by reason (Cursor was told only that more matched outside its access), the budget used, and
the hashes that chain it to the receipt before. Verify chain recomputes the whole log; it catches an edited, deleted or
reordered receipt, not a cut-off tail.

### Automations

![Automations: the approved automation "Refund approval cases for finance", switched off, with one finished test run and its result, and what the finder can read](docs/images/automations.png)

The automation finder proposes one read-only automation from your reviewed workflows, and nothing exists until you
approve it. This one was approved switched off and run once as a test, with its result and receipts (in the sandbox the
finder's run and the test run are samples written by hand). An automation has no tools to act in other apps: it reads
inside the scope you approved and hands back one result. The Skills screen works the same way for small skills the
skill learner drafts: nothing is installed until you press Install.

### Team

![Team, Compare: your refund workflow beside a teammate's version, step by step, with three suggestions that each quote the teammate's step and an Adopt button, and one suggestion memoryd dropped](docs/images/team.png)

Your refund workflow beside a teammate's version of the same job, compared step by step on this Mac (Nina Okafor is one
of the sandbox's invented teammates). The suggestion agent (a sample run, written by hand) proposed three things to
adopt, each quoting the teammate's step word for word; memoryd dropped a fourth whose quote was not in that step.
Nothing changes in your workflow until you press Adopt.

### The guided demo

![The guided demo's panel over Home after its first step: 83 moments stored, 1 never stored, keys and card numbers masked before storage](docs/images/tour.png)

The guided demo runs the story on the live sandbox: 26 steps in 18 chapters, plus 9 use cases under "More". Each step
makes the real call through the same API as the screen's buttons and says in its panel what it did; the first step
resets the sandbox. The run sheet is [docs/demo-runbook.md](docs/demo-runbook.md).

### When the policy file is wrong

![The policy banner: the policy file has an error (an unknown key under ingest), the file's path, and what has stopped until it is fixed](docs/images/policy-banner.png)

While the policy file is missing, unreadable or invalid (here, a misspelt key), memoryd is locked rather than failing:
agents are refused, nothing new is stored, and Memory Layer's own agents do not start. Every screen says what is wrong
and where the file is, and the lock ends by itself once the file is valid.

## The five promises

Every change is judged against these ([docs/build-notes.md](docs/build-notes.md)). Where a promise stops, the line
under it says so.

1. **Masked and in scope.** Nothing reaches an agent or a model unmasked or outside its grant: text, window titles,
   URLs, speaker names, and anything a model wrote from them.
   - Limit: masking finds four kinds of value by pattern: keys, card numbers, emails and phone numbers (keys and card
     numbers before storage by default, the others where a grant asks). A secret in another shape, and any other
     sensitive text, is kept from an agent by its scope (sources, apps, sites, windows, look-back), not by masking.
2. **Receipted.** Every release of memory-derived content leaves one receipt listing what was released (references
   and sizes, never the text), including reads by Memory Layer's own agents and anything sent to a model.
   - Limit: the hash chain shows an edited, deleted or reordered receipt, but not that the newest ones were cut off.
     memoryd does not yet anchor the chain's head outside this Mac; the console shows it so you can keep a copy.
3. **Forgettable.** Forget removes a time range from every store, down to the bytes on disk.
   - Limit: it cannot take back what an agent already received, or a copy a teammate made outside Memory Layer; a team
     space kept in git keeps withdrawn (sealed) items in its history.
4. **Excluded means never stored.** Excluded apps and sites never enter any store, and a new exclusion purges what is
   already there, including anything derived from it.
   - Limit: exclusions match apps, sites and window titles. Everything else in an allowed window is stored, masked as
     the policy says (keys and card numbers by default).
5. **The owner decides.** Nothing is installed, scheduled, automated or shared without your press on a button that
   says so. Screenshots are shown to you only, never to an agent or a model.
   - Limit: memoryd checks that quotes are true and reads are in scope, not that a workflow or automation is right.
     That is your review before you press.

## Quick start: the sandbox and the guided demo

Everything here runs on sample data (a day and four earlier days of work at Orbit, an invented payments company) and
never touches your real data folder. You need macOS, [uv](https://docs.astral.sh/uv/) and pnpm (with Node.js). The
first start downloads the small local embedding model once; without a network, memoryd falls back to keyword search.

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

`--open` (and `--console`) start the console's dev server on port 5173. If 5173 is taken, start the sandbox without
them and the console on another port: `uv run memoryd dev --port 7342 --home <folder>`, then
`MEMORYLAYER_PORT=7342 MEMORYLAYER_HOME=<folder> pnpm --dir console dev --port <port>`; the guided demo is then at
`http://127.0.0.1:<port>/?tour#/`.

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

The same flow as a diagram, with the team space folder:

```mermaid
flowchart LR
    capture["Capture service<br/>records on this Mac"]
    subgraph daemon["memoryd, on 127.0.0.1"]
        ingest["Ingest<br/>never-record list, masking"]
        index[("memory.sqlite<br/>moments, FTS5, vectors")]
        gate["Gate<br/>admit, scope in SQL, release"]
        ledger[("ledger.sqlite<br/>receipts, consent, pause")]
        mcp["MCP server /mcp"]
        api["Control API /v1"]
        teamsvc["Team<br/>share, scan, library"]
    end
    outside["Outside agents<br/>Claude Code, Cursor, Claude Desktop"]
    own["Memory Layer's own agents<br/>routines: headless Claude Code"]
    console["Console<br/>browser or menu-bar app"]
    space[("Team space folder<br/>signed, sealed items")]

    capture -->|"keyed search API"| ingest
    ingest --> index
    index --> gate
    gate -->|"receipt before the answer"| ledger
    gate --> mcp
    mcp --> outside
    mcp --> own
    console -->|"console token"| api
    teamsvc -->|"after your preview and press"| space
    space -->|"scan: verify, then open"| teamsvc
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

Limits: withdrawing an item makes every Memory Layer delete its copy, but not a copy a teammate made outside it; a member
you unpin keeps what they already read; whoever hosts the folder sees who shared how many items and when.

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

## Documentation

| File | What it holds |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | how it is built, file by file: the moment path, masking, the index, the gate, receipts, the store registry, the tool registry, routines, events, the console, team spaces |
| [docs/control-api.md](docs/control-api.md) | the Control API between the console and memoryd, route by route |
| [docs/demo-runbook.md](docs/demo-runbook.md) | the guided demo's run sheet: setup, controls, every step with its timing, what is recorded and what is sample |
| [docs/team.md](docs/team.md) | team spaces: the design, the item format, threats and limits, what is built |
| [docs/build-notes.md](docs/build-notes.md) | the rules for changing anything: the five promises, shared building blocks, conventions, checks before reporting |
| [docs/eval/report.md](docs/eval/report.md) | the scope push-down evaluation: privacy, utility and overhead of five systems |
| [docs/eval/results.json](docs/eval/results.json) | that evaluation's numbers, as data |
| [docs/eval/per_query.json](docs/eval/per_query.json) | that evaluation, query by query |
| [docs/eval/verifier.md](docs/eval/verifier.md) | the workflow verifier evaluation: every mutation, what was refused and what was let through |
| [docs/eval/verifier.json](docs/eval/verifier.json) | every verifier case, with the reference before and after the change |
| [docs/images/](docs/images/) | the screenshots in this README, taken from the sandbox |

The console has its own [console/README.md](console/README.md) (screens, running it, the Tauri shell, the guided demo's
code) and the capture service's build is in [capture/README.md](capture/README.md).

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
docs/               architecture, Control API, demo run sheet, team design, evaluations, build notes, screenshots
bench/              an index benchmark on 100k synthetic moments (not part of the test run)
tests/              pytest suite
```

## What is not done

- Evaluation on a labelled corpus from real capture, at larger scale, and a usability study.
- Team standards, the "adopted" signal and shared automations (team phase T2).
- A standalone signed `.app` (a release build of the Tauri shell has not been tried), Windows, and packaging.
- Anchoring the receipt chain's head outside this Mac: the chain shows edits, not a cut-off tail.
- Checking that a workflow is right, beyond its quotes being true: that is the owner's review.
