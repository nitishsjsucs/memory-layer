# Architecture

How Memory Layer is built, from the code. Each section names the files it describes. The Control API is specified in
[control-api.md](control-api.md), the team design in [team.md](team.md), and the rules for changing anything in
[build-notes.md](build-notes.md).

```
capture service (Rust, on this Mac)
      │ GET /search (keyed, loopback)
      ▼
ingest.py ── never-record list, masking before storage, near-duplicate merge
      ▼
memory.sqlite (index.py): moments · chunks · FTS5 · vectors     scope.py: each grant compiled into the SQL WHERE
      ▼
gate.py ── Call: one admission (token, policy, consent, pause)
      │    Release.entry: one release (fields, masking, budget)   ──►  ledger.sqlite: hash-chained receipts, consent
      ▼
MCP /mcp (tools/: one tool list per caller)
      ├──► outside agents: Claude Code, Cursor, Claude Desktop (through memoryd bridge)
      └──► Memory Layer's own agents (routines/: headless Claude Code, one at a time)

console (React, menu bar) ◄── Control API /v1, console token; events.py ──► GET /v1/events
stores.py: workflows · index · team · routines · skills · automations · assistant · projects (Forget reaches each)
team/: signed, sealed items in a shared folder ◄──► teammates' Memory Layers
```

## The moment path

A moment is one thing seen or heard: a screen grab's text (OCR or accessibility), an audio transcript, or input. It
travels one way:

1. **The capture service** records on the owner's Mac and serves a keyed search API on loopback. `memoryd/capture.py`
   is the client for that pinned contract (`GET /search`, content types `ocr`, `accessibility`, `audio`, `input`) and
   normalises hits into `Moment`s. It never asks the capture service for its own PII filtering, because some of its
   modes call a cloud service.
2. **Ingest** (`memoryd/ingest.py`, run by `Runtime` every 10 s and by `memoryd ingest`) pulls new moments with one
   time cursor per content type, re-reading a short overlap for moments written late. It drops excluded moments,
   masks, merges near-duplicate grabs and writes them to the index (next section).
3. **The index** (`memoryd/index.py`, `memory.sqlite`) stores moments and their chunks, and answers scoped searches.
4. **The gate** (`memoryd/gate.py`) is the only way anything stored leaves: to an outside agent, to one of Memory
   Layer's own agents, or to a model.

`memoryd/retrieval.py` keeps the Phase 0 alternative (`CapturePostFilter`: ask the capture service, filter afterwards)
as the evaluation's baseline; the default is `IndexRetriever` over the index.

## Ingest and masking

- **Never stored.** `ingest.exclude` in the policy (password managers, webmail, banks by default) is passed to the
  capture service as its ignore list (`memoryd capture-args`, used by `capture/run.sh`) and re-checked at ingest, so a
  moment the capture service let through is still dropped. A new rule purges matching moments already stored, and
  every registered store reconciles (`reconcile("excluded")`).
- **Masked before storage.** `memoryd/redact.py` is the only masking code. At ingest it masks the policy's
  `ingest.redact` types (keys and card numbers by default) in every stored string: text, window title, URL and
  speaker. URLs also lose credentials, query values and fragment (`clean_url`); parameter names stay. Masking runs
  again on release with each grant's own types ("redact twice").
- **Merged.** A grab that shares at least 90% of its words (`ingest.merge_similarity`) with the same app and window's
  moment from the previous 10 minutes is merged into it: only its new lines are added, and the moment's span grows.
- **Forgotten stays forgotten.** A moment inside a forgotten range is never stored again: `MemoryIndex.add` re-checks
  the ranges inside its own write transaction. Moments past `ingest.retention_days` are deleted and never re-read.
- **Upgrade.** `MemoryIndex.upgrade` brings an index written by an older memoryd to the current storage version once,
  on start: it masks stored window titles, URLs and speakers as ingest now does, rebuilds the full-text index and
  rewrites the file.

## The index

`memory.sqlite` holds `moments` (source, time span, app, window, URL, domain, speaker), `chunks` (text in pieces of at
most 600 characters: the chunk is the unit an agent receives), an FTS5 table over chunks, and `chunk_vecs` (384-dimension
vectors from BAAI/bge-small-en-v1.5, run on the CPU by `memoryd/embed.py`; the model is downloaded once). Embedding
runs after each ingest pass, outside the ingest lock.

Search is hybrid: FTS5 keywords and vector similarity, fused by reciprocal rank (`RRF_K = 60` in `retrieval.py`).
Vectors farther than a cosine distance of 0.42 are dropped, so an unrelated question gets nothing rather than filler.
**The grant is in the query:** `memoryd/scope.py` compiles a grant (sources, apps, sites, window-title rules,
look-back) and the global exclusions into the SQL `WHERE` clause of both rankings, so out-of-scope moments never take
part in ranking or `LIMIT`. A Python oracle with the same rules (`in_scope`) checks the compiler on random grants in
`tests/test_scope.py`. The owner's own search (console, `memoryd search`) is unscoped; the lens (`memoryd/lens.py`)
shows what an agent would get, as a dry run with no receipt.

Deletion is down to the bytes: `secure_delete` zeroes deleted rows, FTS5 `secure-delete` drops a chunk's terms at once,
and `scrub()` truncates the write-ahead log after every deletion path (Forget, retention, an exclusion purge).

## The gate: one admission, one release

Every MCP tool call runs through one admission path, `Call` in `memoryd/gate.py`: who called, the policy read once,
the decision, the receipt base, and the refuse, fail and allow endings, so each call leaves exactly one receipt. The
checks, in order:

1. unknown or revoked agent → deny `unknown_client` (tokens are stored only as SHA-256 hashes, `clients.json`)
2. the policy file is invalid → deny `policy_invalid` (see the next section)
3. a tool for named clients only → deny with the tool's own reason (for example `internal_tool`)
4. memory paused → deny `paused`
5. purpose not in the policy → deny `purpose_unknown`
6. standing grant in `policy.yaml` → allow
7. approved, unexpired consent → allow, with the scope the owner approved (a snapshot, so later policy edits cannot
   widen it; `memoryd/consent.py`)
8. denied within the last hour → deny `consent_denied`
9. requestable purpose → `consent_pending`: the owner decides in the console, never through the agent
10. otherwise → deny `purpose_not_granted`

Whatever an allowed call releases goes through **one function, `Release.entry`**: it drops fields the grant does not
release, masks with the grant's `redact` list (URLs also lose credentials, query values and fragment), and charges the
grant's character budget one whole entry at a time, so a small budget gives fewer entries, never hollow ones. Item and
character caps (`max_items`, `max_chars`) come from the grant. When matches were withheld the agent gets one fixed line,
never how many or where. Workflows (`memoryd/workflows/release.py`) and team items reach agents through the same
function.

## When the policy file is wrong

memoryd re-reads its policy file whenever it changes. If the file is missing, unreadable or invalid (including an
unknown key at any level), memoryd is locked rather than failing. Every agent call is refused through the gate with
reason `policy_invalid` and a receipt that names the last valid version, or none. An ingest pass fetches, purges and
expires nothing and moves no cursor, so everything is caught up after the fix. Memory Layer's own agents are stopped
and cannot start. The owner keeps the console: a banner on every screen says what is wrong and where the file is;
views that describe things show the last valid file, marked as not in force; anything that would act is refused with a
typed 423. `/v1/status` and `memoryd doctor` say what is wrong. The next valid read ends the lock without a restart.
`memoryd serve` can start locked; one-shot commands refuse with exit code 2. The code is `PolicySource` in
`memoryd/runtime.py`, `PolicyLocked` in `memoryd/policy.py`, the admission path in `memoryd/gate.py`.

memoryd reads `policy/policy.yaml` from the checkout unless `<home>/policy.yaml` exists (or `MEMORYLAYER_POLICY` names
another file), so changing the checkout under a running memoryd changes its policy.

## Receipts

`memoryd/receipts.py` writes one row per call into `ledger.sqlite` (`memoryd/ledger.py`, kept apart from the index
with consent and the pause switch), **before the answer leaves**, committed with `synchronous=FULL`. A receipt holds
references with the characters released from each, what was withheld and why, mask counts, the grant used and a
SHA-256 of the query: never the query or the released text. `get_context` adds a breakdown by part. Each row's
`record_hash` is SHA-256 over the previous hash and the row's canonical body, so editing, deleting or reordering any
row breaks verification from that row on (`memoryd receipts --verify`, the Receipts screen's Verify). The chain alone
cannot show that the newest rows were cut off; the console shows the head hash so it can be kept elsewhere.

Receipts also cover what does not go to an agent: everything sent to a model (`routines/runner.py`'s `ask` refuses to
send without one), Forget (the range and counts), sharing to a team, and the owner's actions on memory, under the client
id `owner` (`memoryd/own_agents.py`).

## The store registry

Forget is a promise about every store, so it is not left to each feature. `memoryd/stores.py` holds the registry;
`build_runtime` in `memoryd/runtime.py` registers each store with what it holds (`memory`, `owner` or `none`), its
paths, `forget(start, end)` and `reconcile(reason)` for moments that went for another reason (`excluded` or
`expired`). Forget runs every store in registration order, each isolated: a failing store is reported on the receipt
and the others still run. `tests/test_stores.py` plants a marker in memory, lets the workflow agents cite it and a skill
draft repeat it, forgets it and reads every file under the data folder byte by byte. `tests/test_forget_everywhere.py`
fills every store at once the way the guided demo does (workflows, a learned skill, an automation's result, an
assistant turn, a share, suggestions and a project status), forgets everything and reads every file; each feature's own
tests do the same for its store.

| Store | Holds | What it keeps | On Forget |
|---|---|---|---|
| `workflows` | memory | `<home>/workflows/`: the catalog, drafts, skill and guide drafts | removes evidence and prose citing the range (before the index, because it reads the moments first) |
| `index` | memory | `memory.sqlite` (and `-wal`, `-shm`) | deletes the moments, zeroes the bytes, records the range so it is never re-imported |
| `team` | memory | `<home>/team/`: library copies, what the owner shared, suggestions, the project agent's drafts | withdraws every shared item whose source cited the range |
| `routines` | memory | `<home>/routines/` log: runs, activity labels, closing notes | replaces every label with its content-free form, drops notes |
| `skills` | memory | `<home>/skills/`: learned skill drafts | deletes a draft whose evidence is gone |
| `automations` | memory | `<home>/routines/auto-*`: proposals, approved automations, their results | removes results and proposals citing the range |
| `assistant` | memory | `<home>/assistant/`: conversations | deletes a turn that read a moment in the range |
| `projects` | owner | the owner's project definitions | nothing (the owner's own words) |

The capture service is reached separately: Forget asks it to delete the range (frames and text), and its result is on
the same receipt.

## The tool registry

`memoryd/tools/` declares every MCP tool once. A module lists its tools in a `TOOLS` tuple (name, description, one-line
summary, arguments with bounds, who may call it, whether it only reads, the handler, both forms of its activity label)
and its name is added to `REGISTRY` in `memoryd/tools/__init__.py`. The MCP server (`memoryd/server.py`,
`tools/mcp.py`), the stdio bridge (`memoryd/bridge.py`), the sandbox's `/v1/demo/agent`, the workflow agents' replay
and the activity labels all read that registry. `dispatch` runs a tool through the gate and refuses to return an
answer that wrote no receipt.

`/mcp` serves each caller the tool list for its token (`REGISTRY.visible_to`): a tool whose `callers` is a set is listed
only to those of Memory Layer's own agents, and a routine's run token lists and runs only the routine's tools. A call
to an unlisted tool is refused and receipted as `unknown_tool`. Which ids are Memory Layer's own is one rule,
`memoryd/own_agents.py` (prefixes `workflow_` and `ml_`).

`get_context` (`tools/context.py`) is built from parts: each is a class with the `ContextPart` shape (name, what,
source, follow-up tool, weight, `max_items`, `gather`) registered with `register(part)`. Workflows, recent activity
and memory are built in; `tools/team_context.py` adds the team part. One admission and one receipt cover the call;
each part may spend only its share of what the parts before it left.

## Routines and the runner

Memory Layer's own agents are routines (`memoryd/routines/`), each declared once in
`memoryd/routines/builtin/<id>/routine.md`: front matter (client id, purpose, tools, model, timeout, schedule, whether
it is on by default, an optional group) and the prompt as the body (`declaration.py`). The built-ins are the four
workflow agents (group `workflows`), `assistant`, `automate`, `skill-learner`, `team-learn` and `team-digest`; each
approved automation is a routine of its own under `<home>/routines/`.

- **The runner** (`runner.py`) runs a routine as headless Claude Code with a token minted for that run and those tools
  alone, revoked when it ends; the kickoff goes in on standard input and the prompt in a private temp file, never on
  the command line; built-in tools are off; a wall-clock timeout ends silent runs. `process.py` puts the child in its
  own process group and ends the whole group however the run ends. `ask` is the one helper for a single structured
  question with no tools (used by voice answers and skill and guide drafting): it writes the receipt before anything
  is sent.
- **The board** (`board.py`) is the switchboard: on and off per routine or group (`<home>/routines/settings.json`),
  the schedule, and **one model-using slot**: one run at a time, an owner's start refused with the name of what is
  running. Every start and every switch-on passes `Routines.check`, whatever the route; a feature passes `via` and
  declares its own rules, and refusals are a typed `StartRefused(code, message, status)`. Nothing starts while memory
  is paused or the policy file is invalid.
- **The log** (`log.py`) keeps each routine's last runs; it is a registered store.
- **Replay.** Tests and the sandbox use scripted drivers and recorded runs; nothing in the test suite or the guided
  demo starts Claude Code. Each fixture says whether it is `recorded` (a real model run) or `by_hand`.

What each routine sends to a model is listed in the [README](../README.md#memory-layers-own-agents).

## Events

`memoryd/events.py` is the bus that tells the console something changed, so it does not poll. Events are signals,
never content: a kind and a few ids or counts, and `publish` refuses keys such as `text`, `query`, `window`, `url` or
`title`. The kinds are `ingest`, `receipt`, `consent`, `pause`, `forget`, `catalog`, `routine`, `assistant`, `team`
and `policy`. The console reads them from `GET /v1/events` (a stream with a short replay buffer) and then reads the
details through the Control API, where masking, scope and receipts live.

## The console

`console/` is one Vite + React 19 + TypeScript + Tailwind + shadcn/ui app with two surfaces: the console window and
the menu-bar popover, inside a Tauri 2 shell (`console/src-tauri/`). It talks only to memoryd on 127.0.0.1 through the
Control API (`memoryd/control.py` and each feature's own routes: `assistant/routes.py`, `automate/routes.py`,
`skills/routes.py`, `team/api.py`, `team/projects_api.py`, `voice.py`, `console_views.py`), with a console token
memoryd writes to `<home>/run/console.token` on every start. The browser never sees the token: the dev server's proxy
or the Tauri shell adds it. Frames (the screenshot behind a moment) are fetched for the owner only (`memoryd/frames.py`)
and never go to an agent, a model or a share. The screens are listed in [console/README.md](../console/README.md).

## Team spaces and the item format

A team space is a folder every member can reach (a git repository, a synced drive, a network share);
`memoryd/team/space.py` lays it out as `team.json`, `members/<member_id>.json` (self-signed cards),
`items/<member_id>/<item_id>.json` and `withdrawn/<member_id>/<item_id>.json`. memoryd never syncs the folder and
treats everything in it as untrusted: size-capped, regular files only, accepted only after `check_item` passes. Each
member writes only under their own id.

An item (`memoryd/team/crypto.py`) is signed by its author and sealed for the author's roster:

```
{"format": 1,
 "header": {"space", "id", "version", "kind", "author", "created"},
 "body":   {"alg": "chacha20poly1305", "nonce", "ciphertext", "commit"},
 "keys":   {"<member_id>": {"epk", "nonce", "wrapped"}, ...},
 "sig":    Ed25519 over canonical({"header", "body"})}
```

The body is ChaCha20-Poly1305 under a random content key with the header as associated data; `commit` binds the body to
that key so every reader opens the same bytes; the key is wrapped per recipient with X25519 and HKDF-SHA256. What a
share contains is built by `team/projection.py` (masked, previewed byte for byte before the owner presses Share);
accepted items are copied into the local library (`team/library.py`, `<home>/team/library/`), which is all agents and
the console read. Comparison (`team/compare.py`) is local and deterministic. The design, the threat model and what is
not built are in [team.md](team.md).
