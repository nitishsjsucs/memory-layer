# Memory Layer

A local-first memory layer for AI agents. The capture service records what you see and hear on your Mac;
`memoryd` keeps its own index of that memory and is the purpose-aware privacy gate that is the only way agents
(Claude Code, Cursor, Claude Desktop) reach it, over MCP. The console is where you approve, pause and audit.
Everything binds to 127.0.0.1. This repository is private.

**Status: Phase 1 (own index and console v0).** Agents call `search_memory` with a declared purpose. The gate
checks the agent's token, its standing grant or an approved consent, and the pause switch. It then searches
`memory.sqlite` with the grant compiled into the SQL query, so out-of-scope moments never reach ranking. Finally it
minimises and masks the result and writes a hash-chained receipt before answering. An agent that asks for a
purpose it does not hold, but may request, gets `consent_pending`; you decide in the console, and it retries.

**The goal: turn how you work into context agents can use, safely.** Memory Layer's own workflow agents
(`memoryd/workflows/`) map the jobs you repeat: what starts each one, its steps (every action, input, decision and
check quoting the moment it was seen in), the variations, the handoffs, where it waits, and how long it takes. Four
agents share drafts: Discover proposes, Deepen reads every occurrence, Review rereads the sources and publishes,
Maintain keeps the catalog current. Each is Claude Code (headless) connected only to memoryd as its own agent, so
every read goes through the gate under your `workflow_mapping` consent. The model plans and memoryd checks: a workflow
is saved only if every quote appears word for word in a moment that agent could read, at that second, in that app;
timing is computed from verified start and end moments. Outside agents get the catalog through `find_workflows` and
`get_workflow`, shaped by their own access: in full, only the steps they could have read themselves, or not at all.

## Quick start

```bash
uv sync
uv run memoryd demo                       # the advisor demo: ingest, two agents, consent, pause, lens, receipts
uv run memoryd demo --retrieval capture   # the same demo on the Phase 0 post-filter baseline
uv run pytest -q                          # scope oracle, crowding, consent, pause, lens, ingest, receipts, Control API
```

Guided demo of every use case, live on a sample day (see `docs/demo-runbook.md`):

```bash
uv run memoryd dev --open     # sample capture + sandbox memoryd + console, opens the click-through tour
```

Console development (see `console/README.md`):

```bash
uv run memoryd dev                                        # sample day + memoryd on :7341 with seeded requests
cd console && MEMORYLAYER_HOME=~/.memorylayer-dev pnpm dev  # http://localhost:5173/#/ and /#/popover
```

## Run against the capture service

```bash
export MEMORYLAYER_CAPTURE_URL=http://127.0.0.1:3030
export MEMORYLAYER_CAPTURE_KEY=<capture API key>   # the capture API must require a key
uv run memoryd doctor                               # capture keyed, policy valid, index and receipts, no agent reaches capture directly
uv run memoryd connect cursor --name Cursor         # prints the MCP config to paste; the token is shown once
uv run memoryd connect claude_desktop --install claude-desktop   # or write it for you (backs the file up first)
uv run memoryd serve                                # MCP at /mcp, console API at /v1, ingest every 10 s
```

Claude Code is connected to the sandbox for this folder only (`claude mcp get memory-layer`; remove with
`claude mcp remove memory-layer -s local`). Its token lives in the sandbox's `clients.json`, which `memoryd dev` keeps
across restarts. Against the real `memoryd` that token is unknown, so requests are denied.

Without capture running, serve the sample day on the real contract: `uv run memoryd fixture-capture --port 3030 --key <key>`.

| Command | What it does |
| --- | --- |
| `memoryd ingest` | one ingest pass now |
| `memoryd compact` | merge near-duplicate moments already in the index (the same rule ingest now applies) |
| `memoryd search "webhook"` | search your own memory (you are the owner; unscoped) |
| `memoryd lens cursor coding_help "webhook"` | what an agent would get, as a dry run with no receipt |
| `memoryd consent list` / `approve <id> --for 1h` / `deny <id>` / `revoke <id>` | answer agents' requests (`once`, `1h`, `today`, `7d`) |
| `memoryd forget --last 15m` (or `--from … --to …`) | permanently delete a time range from the index and the capture service; it is never re-imported, and a receipt records the range and counts. A running memoryd does it (the command asks it over the Control API and says so); only when none answers does the command do it itself |
| `memoryd pause [--minutes 15]` / `memoryd resume` | deny every agent request, stop ingest, and stop the capture service's recording |
| `memoryd receipts [--tail N] [--verify] [--export f.jsonl]` | read, verify or export the receipt chain |
| `memoryd service install` / `uninstall` / `status` | start `memoryd` and the capture service at login (macOS LaunchAgents, logs in `~/.memorylayer/logs`); `--dry-run` shows the files |
| `memoryd eval [--out docs/eval]` | the Phase 3 evaluation: 5 systems × 56 queries on a seeded corpus (leaks, recall, latency); see [docs/eval/report.md](docs/eval/report.md). With `--verifier`: the workflow verifier, every published quote and citation of the recorded run changed one way at a time (refused, dropped or let through, and why); see [docs/eval/verifier.md](docs/eval/verifier.md) |
| `memoryd stats --seconds 30` | CPU and memory of memoryd and the capture service |
| `memoryd revoke <agent>` | revoke an agent's token |

Settings, all optional:
- `MEMORYLAYER_HOME`: data folder, default `~/.memorylayer`.
- `MEMORYLAYER_PORT`: default 7341.
- `MEMORYLAYER_RETRIEVAL`: `index`, or `capture` for the Phase 0 baseline.
- `MEMORYLAYER_INGEST_INTERVAL`: default 10 s.
- `MEMORYLAYER_BACKFILL_HOURS`: default 168.
- `MEMORYLAYER_NOTIFY`: macOS notification on a consent request, default 1.
- `MEMORYLAYER_POLICY`: path to the policy file.

## How a request flows

1. **Authenticate.** Each agent sends its own bearer token. Only SHA-256 hashes are stored (`clients.json`).
2. **Decide.** Unknown agent → deny. Paused → deny. Unknown purpose → deny. Standing grant in `policy.yaml` → allow.
   Approved, unexpired consent → allow with the scope you approved. Denied in the last hour → deny. Requestable
   purpose → `consent_pending` with a retry hint. Otherwise → deny.
3. **Scope, in the query.** Search is hybrid: FTS5 keywords plus local embeddings (bge-small, ONNX on the CPU, nothing
   leaves the machine), fused by reciprocal rank. Both rankings carry the grant in their WHERE clause, and vectors
   farther than a cosine distance of 0.42 are dropped, so unrelated questions get nothing rather than filler.
   `MEMORYLAYER_SEARCH=keyword` turns embeddings off. `memoryd/scope.py` compiles the grant (sources, apps, sites, window-title rules,
   look-back) and the global exclusions into the SQL WHERE clause of the FTS5 search. A Python oracle with the
   same rules checks it on random grants in the tests.
4. **Minimise.** The grant caps snippets (`max_items`) and characters (`max_chars`). Each snippet is one chunk of
   at most 600 characters. Only the grant's `fields` leave the gate. Every string that leaves (text, app, window
   title, URL, speaker, anything a summary or a workflow quotes) goes through one function, `Release.entry` in
   `gate.py`: it drops a field the grant does not release, masks with the grant's `redact` list (URLs also lose
   credentials, query values and fragment), and charges the character budget one whole entry at a time, so a small
   budget gives fewer entries, never hollow ones.
5. **Receipt.** One hash-chained row per call in `ledger.sqlite`, written before the answer leaves. It stores
   references with the number of characters released from each, mask counts, the grant used and a hash of the query,
   never the query or the released text. A read cut short by its window limit says so on the answer and the receipt.
6. **Answer.** Snippets, `consent_pending`, or a reasoned denial. When matches were withheld, the agent gets one
   fixed line, never how many or where.

Ingest (`memoryd/ingest.py`) pulls from the capture service's search API with one time cursor per content type:
ocr, accessibility, audio and input. Apps, windows and sites in `ingest.exclude` (password managers, webmail, banks)
are never recorded, because `capture/run.sh` passes them to the capture service. Ingest re-checks them anyway and drops any match.
They are purged if a new rule matches what is already stored. Keys and card numbers (`ingest.redact`) are
masked before storage, in the text, window title, URL and speaker alike. URLs are stored without credentials, query
values or fragment (the parameter names stay: workflow discovery tells pages apart by them). An index written by an
older memoryd is masked the same way once, on the first start.

Forget, retention and an exclusion purge delete down to the bytes: deleted rows are zeroed in place
(`secure_delete`), the full-text index drops their terms at once (FTS5 `secure-delete`, or one merge for a big purge),
and the write-ahead log is truncated afterwards, so the text cannot be read back from `memory.sqlite`, `-wal` or
`-shm`. The data folder is private: folders 0700, files 0600 (fixed on every start, also for older installs; the
capture service's own `capture/` folder is made 0700 but its files are its own). The ledger commits with
`synchronous=FULL`, so a receipt survives a power cut once its answer has gone out.

The capture service grabs a window every few seconds, so most grabs repeat the last one. A grab that shares at least
90% of its words (`ingest.merge_similarity`) with the same app and window's moment from the previous 10 minutes is
merged into it. Only its new lines are added, as their own small chunk, and the moment's span (`last_ts`) grows.
Forget deletes every moment whose span overlaps the range. App and window names lose invisible direction marks
(for example U+200E before "WhatsApp"), so rules that name an app match. On a first real day this halved the index:
634 moments became 332, and 11,133 chunks became 5,627.

MCP tools (declared once, in `memoryd/tools/`; the server, the stdio bridge, replay and the sandbox all derive from it):
- `get_context(task, purpose, time_range?)`: start here. The context a task needs in one call, inside the agent's access
  for that purpose: the reviewed workflow or two that best match the task (shaped by its access exactly as `find_workflows`
  and `get_workflow` shape them, the best one in full when it fits), what the user did in the last 24 hours that relates
  to it, and the most relevant moments. Each part says what it is, where it came from and which tool gives more. Matching
  is the index's keyword and embedding search plus the catalog; no model. One admission, one budget (each part may
  spend only its share of what the parts before it left, so none starves another), one receipt with a breakdown by part.
- `search_memory(query, purpose, time_range?, limit?, start?, end?, app?)`: answer a question.
- `recent_activity(purpose, time_range?, limit?, start?, end?, app?)`: "what was I just doing" (the last hour by
  default), oldest first; with `start`, read forward from that time (a session in full).
- `activity_summary(purpose, start?, end?, app?, q?, max_snippets?, max_snippet_chars?)`: where an interval's time went
  (apps, windows, sessions, key texts, starred sessions).
- `reconstruct_day(purpose, day?, limit?)`: one day as work sessions, each named by its workflow.
- `find_workflows(purpose, q?, limit?)`: the catalog of work the user repeats, shaped by the agent's access.
- `get_workflow(purpose, workflow_id)`: one workflow in full: procedure with verified quotes, timing, variations,
  bottlenecks, open questions and the owner's notes.
- `my_access()`: what the agent holds and can request.
- `request_access(purpose, reason?)`: ask the user up front; the reason appears on the consent card as the agent's words.
- `workflow_workspace(action, …)`: only for Memory Layer's own workflow agents (drafts, handoffs, publish, finish).
  Other agents never see it: `/mcp` serves each caller the tool list for its token (a call to an unlisted tool is
  refused and receipted as `unknown_tool`). A routine's run token is minted for the routine's tools and lists and runs
  only those. Which ids are Memory Layer's own is one rule, `memoryd/own_agents.py`;
  a tool can be restricted only to ids that rule accepts.
- `skill_inventory` and `skill_save`: only for the skill learner, a routine that is off by default. When it sees the
  same method on two different days it saves one small skill as a draft; memoryd checks every quote word for word and
  the owner decides on the Skills screen whether to install it. It does not read other AI tools' chat histories.
  See [Skills](docs/control-api.md#skills-skill-learning).

To add a tool, write a module in `memoryd/tools/` that declares it in a `TOOLS` tuple (name, description, one-line
summary, arguments, handler, both activity-label forms; see `memoryd/tools/registry.py`) and add the module's name to
`REGISTRY` in `memoryd/tools/__init__.py`. To add a part to `get_context` (what teammates published, say), write a
class with the `ContextPart` shape in `memoryd/tools/context.py` (name, what, source, follow_up, weight, max_items and
`gather(ask, rel, items) -> Found`, and optionally `applies(ask)` to leave the part out for some grants) and call
`register(part)` from a module memoryd imports at start-up; the tool, its budget division and its receipt need no
change. The console's Control API is specified in
[docs/control-api.md](docs/control-api.md); it uses a per-start token in `run/console.token`.

<!-- Team (learning from each other) -->
**Team.** Teammates share reviewed workflows, skills and notes through a shared folder, signed and sealed for the
members each one pinned ([docs/team.md](docs/team.md)). The console's Team screen compares one of your workflows with
a teammate's version, and Memory Layer's team learning agent (routine `team-learn`, off by default, started only from
a comparison) suggests at most three things to adopt, each quoting the teammate's step word for word or dropped by
memoryd. Adopt adds a line to your notes on that workflow; nothing is shared without your preview and press.
`memoryd dev` adds two invented teammates at Orbit.

**Projects.** A project is a name and a scope (apps, sites, window titles, keywords) kept on your Mac; teammates'
decisions, statuses and handoffs for a project with the same name show on the Projects screen. Memory Layer's project
agent (routine `team-digest`, off by default, started by you for one project) reads only your moments inside that scope
and drafts a status whose every bullet cites moments memoryd checked; you edit it and press Share, or not. An agent
reads team content through `team_context`, or `get_context`, only with a grant that has `team_items`
([Projects](docs/control-api.md#projects-shared-project-context)).

## Layout

```
memoryd/
  capture.py      capture service search client (the pinned contract)
  ingest.py       time cursors, exclusion re-check, redaction before storage
  index.py        memory.sqlite: moments, chunks, FTS5; scoped and owner search; lens overlay; scrub and upgrade
  scope.py        grant → SQL WHERE (and the Python oracle)
  retrieval.py    IndexRetriever (Phase 1) and CapturePostFilter (Phase 0 baseline)
  gate.py         decisions, one admission path per call (Call), what leaves (Release), receipts
  tools/          the MCP tools, one registry: memory reads, workflow reads, access, the agents' workspace; MCP servers
  lens.py         the owner's lens: what an agent would get, as a dry run
  workflows/      the workflow agents and their catalog:
    workspace.py    shared drafts, handoffs, checkpoints and the discovery cycle (who may change what, and when)
    evidence.py     the server-side checks: citations resolved exactly, quotes matched, timing computed, quality graded
    catalog.py      catalog.json: atomic publish, stable ids, owner edits and corrections kept, history, forget
    agents.py       the discovery cycle: which of the four agents runs next; record and replay
    prompts/        the agents' instructions
    variables.py    inputs and outputs: values in the text become {name} references; checks agents' suggestions
    release.py      what an outside agent may see of a workflow, by its own scope
    activity.py     work sessions and the activity overview the agents start from
    drafting.py     Markdown export, skill and guide drafts, skill install
    frame_layout.py the owner's order and hidden frames on a workflow's steps (references only)
  routines/       Memory Layer's own agents: one file declares each (builtin/), one runner (Claude Code headless, its
                  own process group), the switchboard and schedule, and their log; `ask` for one structured question
  assistant/      the owner's assistant panel: one turn = one run of the `assistant` routine; the open page's context;
                  conversations under <home>/assistant/ (forgettable); proposals applied only by the owner
  consent.py      consent queue: pending → approved/denied, expiry, once, revoke
  receipts.py     hash-chained receipts table
  ledger.py       ledger.sqlite (receipts, consent, pause)
  control.py      Control API v1 for the console
  frames.py       the screenshot behind a moment, fetched for the owner only (never an agent, a model or a share)
  server.py       MCP (one tool list per caller) + Control API app (loopback, CORS for the console only)
  bridge.py       `memoryd bridge`: stdio MCP for agents that launch a command, forwarding to memoryd
  runtime.py      wiring, background ingest, notifications
  sampler.py      CPU and memory sampler
  voice.py        voice answers: the capture service transcribes on this Mac, one checked fill (docs/control-api.md)
  cli.py, demo.py, doctor.py, policy.py, redact.py, clients.py, connect.py, config.py, db.py
  skills/         skill learning: the learner's checks, learned drafts (<home>/skills/), install, Forget, replay
policy/           policy.yaml (ingest rules, purposes with consent scopes, standing grants)
console/          console v0: React + shadcn, Tauri 2 menu-bar shell
docs/             control-api.md
fixtures/         sample capture day and sample work week (make_work_week.py) for development, tests and the demo
tests/            pytest suite
```

Still to come: `capture/` (the Rust capture service, with Yashwanth). After 295A: embeddings with sqlite-vec
and RRF behind a flag, retention and delete-range, packaging, and Windows. The evaluation in Phase 3 compares
push-down against the post-filter baseline kept here (`--retrieval capture`).

Automate my work (`memoryd/automate/`, the Automations screen): the automation finder, a routine that is off until the
owner starts it, reads the reviewed workflows and proposes one read-only automation through its own tool
(`automation_workspace`, `memoryd/tools/automate.py`); memoryd checks the proposal, and only the owner's approval creates
it, switched off, in `<home>/routines/<id>/` with its own client and a standing grant in the consent ledger. Its results
are a registered store that Forget, exclusions and retention reach. Routes: docs/control-api.md, "Automations".

## Phase 1 owners

- Yashwanth: ingestor (time cursors, exclusion re-check), CPU and memory sampler, capture service set-up.
- Nitish: `memory.sqlite` (moments, chunks, FTS5), the scope compiler, keyword search for agents and console, the lens.
- Shilpa: consent queue (`consent_pending` + retry), receipts table with chain verify, Control API.
- All: console v0 (menu-bar popover with pause, consent card, receipts list, search with the lens).
