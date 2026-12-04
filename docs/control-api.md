# Control API v1 (console ↔ memoryd)

The console (Tauri menu-bar app, or the browser during development) talks to `memoryd` over HTTP on loopback.
Agents never use this API; they use MCP at `/mcp`, which lists each agent the tools its token may call (each of
Memory Layer's own agents also sees its internal tools, such as the workflow agents' `workflow_workspace`; no outside
agent does). The tools are declared once, in `memoryd/tools/`.

- **Base URL:** `http://127.0.0.1:7341` (`MEMORYLAYER_PORT` changes the port).
- **Auth:** `Authorization: Bearer <console token>`. The token is rewritten to `~/.memorylayer/run/console.token`
  (mode 0600) every time `memoryd serve` starts. The Tauri shell reads that file; the Vite dev server proxies `/v1`
  and adds the header itself, so the browser never sees the token.
- **CORS:** allowed only for `http://localhost:*`, `http://127.0.0.1:*`, `tauri://localhost` and `http://tauri.localhost`.
- **Times** are ISO 8601 UTC strings ending in `Z`. **Errors** are `{"error": "<message>"}` with a 4xx status.
- `401` for a missing or wrong token. `404` for an unknown id. `400` for a bad body.
- `409` `{"error", "code"}` when a routine may not start or be switched on now: `paused`, or a feature's own rule
  (`access_ended`, `question_only`, `disclosure`, `off`, `needs_item`; see [Routines](#routines-memory-layers-own-agents)).
- `423` `{"error", "code": "policy_invalid", "policy"}` from a route that would act while the policy file is invalid
  (memoryd is locked; `policy` is the state `/v1/status` shows). A routine start refused for the same reason is
  `423` `{"error", "code": "policy_invalid"}`. Routes that only describe keep answering, from the last valid file. See
  [When the policy file is wrong](architecture.md#when-the-policy-file-is-wrong).

## Contents

- [Status and pause](#status-and-pause)
- [Live updates (event stream)](#live-updates-event-stream)
- [Policy (read-only in v0)](#policy-read-only-in-v0)
- [Agents](#agents)
  - [Memory Layer's own agents](#memory-layers-own-agents)
- [Consent](#consent)
- [Receipts](#receipts)
- [Search (the owner's own memory)](#search-the-owners-own-memory)
- [Lens: see as an agent (dry run, no receipt)](#lens-see-as-an-agent-dry-run-no-receipt)
- [Frames (the screenshot behind a moment; the owner only)](#frames-the-screenshot-behind-a-moment-the-owner-only)
- [Workflows (the catalog the workflow agents keep)](#workflows-the-catalog-the-workflow-agents-keep)
  - [Variables (inputs and outputs)](#variables-inputs-and-outputs)
  - [The workflow agents](#the-workflow-agents)
  - [When evidence goes](#when-evidence-goes)
  - [Voice answers (the owner speaks instead of typing)](#voice-answers-the-owner-speaks-instead-of-typing)
- [Routines (Memory Layer's own agents)](#routines-memory-layers-own-agents)
  - [How a routine runs](#how-a-routine-runs)
  - [Adding a routine](#adding-a-routine)
- [Skills (skill learning)](#skills-skill-learning)
  - [The learner's two tools (`memoryd/tools/skills.py`)](#the-learners-two-tools-memorydtoolsskillspy)
  - [Routes](#routes)
  - [Forget, exclusions and retention](#forget-exclusions-and-retention)
- [Automations (Automate my work)](#automations-automate-my-work)
- [The owner's assistant](#the-owners-assistant)
- [Team (learning from each other)](#team-learning-from-each-other)
  - [You and your spaces](#you-and-your-spaces)
  - [Members](#members)
  - [Sharing](#sharing)
  - [Reading](#reading)
  - [Suggestions (the team learning agent)](#suggestions-the-team-learning-agent)
  - [Sandbox](#sandbox)
- [Projects (shared project context)](#projects-shared-project-context)
  - [Your projects](#your-projects)
  - [Notes](#notes)
  - [The project agent's drafts](#the-project-agents-drafts)
  - [Team content for agents](#team-content-for-agents)
  - [Sandbox](#sandbox-1)
- [Guided demo (sandbox only)](#guided-demo-sandbox-only)

## Status and pause

`GET /v1/status`

```json
{
  "paused": false, "paused_until": null,
  "retrieval": "index",
  "policy": {"valid": true, "path": "/…/policy.yaml", "version": 1, "sha256": "3f9a1c2b7d10", "error": null, "since": null},
  "index": {"moments": 16, "by_source": {"screen": 12, "audio": 3, "input": 1},
            "first": "2026-12-02T17:12:04Z", "last": "2026-12-02T23:01:09Z",
            "last_ingest": "2026-12-02T23:30:00Z", "excluded_total": 1, "merged_total": 4},
  "capture": {"ok": true, "url": "http://127.0.0.1:3030", "error": null, "recording": {"screen": true, "audio": true}},
  "consent_pending": 1, "agents": 2, "receipts": 9,
  "workflows": {"revision": 4, "count": 3, "unreviewed": 2, "running": false},
  "resources": {"memoryd": {"cpu_pct": 0.4, "cpu_pct_machine": 0.05, "rss_mb": 61.2},
                "capture": {"cpu_pct": 7.9, "cpu_pct_machine": 0.99, "rss_mb": 410.0}}
}
```

`resources.capture` is `null` when the capture process cannot be found.
`policy` says whether the policy file is valid and where it is; while it is not, `error` says what is wrong and `since`
when it became invalid, and `version` and `sha256` are the last valid file's (null if there was none).
`index` reads counters the index keeps up to date as it writes, plus two index lookups, so polling it every few
seconds stays cheap however large the index grows.
`agents` counts active outside agents only (see [Memory Layer's own agents](#memory-layers-own-agents)). `workflows` is
the catalog's revision, its current (not archived) workflows, how many are not reviewed, and whether the workflow
agents are running; the catalog is parsed once per change of its file, so this too is cheap to poll. The console
refetches catalog views on a `catalog` event (see [Live updates](#live-updates-event-stream)), or when `revision`
moves while the event stream is down, instead of polling the catalog.

`GET /v1/home` → everything the console's Home screen needs that the status does not, in one read (it changes nothing):

```json
{"now": "…Z", "today_from": "…Z (local midnight)",
 "needs_you": {
   "consent": {"count": 1, "items": [{"id", "client_id", "agent_name", "purpose", "requested_at", "request_expires_at", "requests"}]},
   "changed": {"count": 0, "items": [<workflow brief>]},
   "evidence": {"count": 1, "items": [<workflow brief> + "at"]},
   "unreviewed": {"count": 2, "items": [<workflow brief>]},
   "questions": {"count": 5, "workflows": 2, "items": [{"id", "title", "count", "first"}]}},
 "agents_today": [{"id": "cursor", "name": "Cursor", "status": "active", "requests": 3, "allowed": 2, "refused": 0, "asked": 1,
                   "released": 9, "tools": {"search_memory": 3}, "last": {"seq", "ts", "tool", "purpose", "decision", "released"} | null}],
 "workflows": {"count": 3, "archived": 0, "shared": 1, "revision": 4, "checked_through": "…Z", "running": false,
               "enabled": true, "schedule_hours": 24, "resumable": false,
               "last_run": {"state", "started_at", "finished_at", "changes", "error"} | null}}
```

- A workflow brief is `{"id", "title", "revision", "reviewStatus", "reviewReset", "evidenceDeleted", "evidenceExpired",
  "textRemoved", "userEditedAt"}`. Each group lists its first 5; `count` is always the whole.
- Each current workflow is in at most one group, the most specific first: `changed` (`reviewReset.reason: "changed"`),
  `evidence` (Forget, an exclusion or retention changed it and the owner has not acted since: a review reset by
  deleted evidence, or a `textRemoved`, `evidenceExpired` or `evidenceDeleted` newer than `userEditedAt`; `at` is the
  newest of them), then `unreviewed`. `questions` counts the agents' open questions (the workflow's and its steps').
- `agents_today` has every active outside agent, and any other client id that made a request since local midnight
  (`unknown` for a request with a bad token). `refused` counts `deny` and `error`; `asked`, `pending`. Memory Layer's own
  agents and the owner's actions are left out.

`POST /v1/pause` body `{"minutes": 15}` (or `{"minutes": null}` = until resumed) →
`{"paused": true, "paused_until": "…Z" | null, "capture": {"recording": {"screen": false, "audio": false}, "error": null}}`.
While paused:
- Every agent request is denied with reason `paused`, and nothing is searched.
- Ingestion stops.
- The capture service's screen and audio recording is stopped.

A timed pause restarts recording when it runs out. memoryd checks every 5 seconds.

`POST /v1/resume` → `{"paused": false, "paused_until": null, "capture": {"recording": {…}, "error": null}}`. memoryd only
restarts the recording it stopped itself. Audio devices can take a couple of seconds to come back.

`POST /v1/forget` body `{"last_minutes": 60}` or `{"from": "…Z", "to": "…Z"}` →
`{"from", "to", "index": {"moments": 12, "by_source": {…}, "scrubbed": true}, "capture": {"frames_deleted": 40, …} | null, "capture_error": null | "…", "receipt_id": 31, "owner_words": […]}`.
- It permanently deletes the range from memory.sqlite (moments, chunks, vectors) and from the capture service.
- The deleted text is gone from the files too (zeroed pages, full-text terms removed, write-ahead log truncated).
  `scrubbed: false` means a reader held the write-ahead log for 10 s; memoryd truncates it on its next ingest pass.
- `memoryd forget` in the terminal calls this route on the running memoryd (with `run/console.token`).
- The range is remembered, so ingest never re-imports it, even when the capture service could not delete its copy (`capture_error`).
- One receipt (tool `forget`, client `owner`) records the range and the counts.
- The workflow side goes too, counted under `index.workflow_citations` (`workflows`, `deleted`, `drafts`, `notes`,
  `skill_drafts`, `agent_log`). The rules are in [When evidence goes](#when-evidence-goes); in short:
  - quotes and references in the range are removed from every workflow, its saved versions and the backup;
  - a workflow left with no evidence is deleted with its versions (`deleted`);
  - drafts citing the range lose their payload and are closed as rejected (`drafts`);
  - stars inside the range are removed;
  - the agents' notes and research notes that could cover the range are replaced or dropped (`notes`);
  - skill drafts and guides built from a changed workflow are deleted (`skill_drafts`); skills already installed into an agent's folder are left alone;
  - search queries, draft titles and closing notes are scrubbed from the routines' log, every routine's runs and the
    workflow cycle (`agent_log`; when only the routines store found something, `stores.routines`). This covers every
    routine's whole log, not only runs inside the forgotten range: a label or a note does not say which moments it came
    from.
  - Every running routine is stopped first (a running agent update can be resumed).
- Text the owner typed is never changed: their edits to a workflow (fields, steps, details), its notes and answers
  (applied assistant proposals land there), the review note, their variables, the profile, star notes and an edited
  automation prompt. `owner_words` lists the places where that text, in the current record or a saved version, still
  holds a detail (an identifier, as Forget's prose check finds them) that only the forgotten moments held, so the owner
  can remove it by hand: `[{"where": "workflow" | "profile" | "star" | "automation", "id": "wf-…" | null, "title": "…" | null,
  "field": "trigger" | "stages[1].description" | "stages[1].procedure[0]" | "userCorrection" | "reviewNote" |
  "variables[0].description" | "about" | "note" | "prompt" | …, "current": true, "versions": [3], "details": ["ORD-20911"]}]`
  (`current`: the live text holds it; `versions`: revisions of saved versions that do; `details`: at most 5, as the
  owner wrote them; a star also has `at`, its start). Always present, empty when nothing matches. It is in this answer only: never on the receipt.

`GET /v1/forget/preview?from=…Z&to=…Z` (or `?last_minutes=60`) → what that Forget would remove, without removing
anything or writing a receipt:

```json
{"from": "…Z", "to": "…Z", "moments": 12, "by_source": {"screen": 11, "audio": 1}, "first": "…Z", "last": "…Z",
 "workflows": [{"id", "title", "archived": false, "reviewStatus": "reviewed", "shared": true, "moments": 3, "deleted": false,
                "skill": true, "guide": false}],
 "agent_drafts": 1, "stars": 1, "agents_running": false,
 "team": [{"id", "kind": "workflow", "title", "space"}]}
```

- `team`: the items the owner shared that this Forget withdraws (an item that cited a time in the range, one whose
  source workflow loses evidence, a note citing a moment about to be deleted). Forget also withdraws an item whose
  source loses only prose the range held; which words go is not previewed, so neither is that item.
- `moments` uses Forget's own selection (any moment whose span overlaps the range); `workflows` lists those citing a
  moment Forget would delete (`moments`: how many of their cited moments), with `deleted` when nothing would be left
  and the workflow would go with its versions. A listed workflow that is `shared` stops being shared until the owner
  reviews it again. `skill` and `guide`: drafts built from it that Forget deletes.
- Not previewed: which of the agents' words go (that depends on what the rest of memory still holds) and what the
  capture service deletes.

`POST /v1/ingest` → runs one ingest pass now:
`{"fetched": 17, "added": 16, "duplicates": 0, "excluded": 1, "masked": {"API_KEY": 1, "CARD": 1}, "purged": 0, "errors": [], "seconds": 0.05}`

When a pass purges moments under a new exclusion rule (`purged`) or retention expires them, the workflow catalog is
reconciled in the same pass (see [When evidence goes](#when-evidence-goes)). While the policy file is invalid a pass
fetches, purges and expires nothing and moves no cursor: the report has `"stopped": "policy_invalid"` and `why` (the
error), and the next pass after the fix catches up.

## Live updates (event stream)

`GET /v1/events` (console token only) → `text/event-stream`: memoryd's change signals (`memoryd/events.py`) as they
are published, so the console refetches what changed instead of polling. One connection per console window.

```
retry: 2000

id: 3f9a1c2b.41
event: hello
data: {"resumed":false,"heartbeat_s":15.0}

id: 3f9a1c2b.42
event: receipt
data: {"seq":42,"kind":"receipt","at":1796359653.87,"receipt_seq":117,"client_id":"cursor","tool":"search_memory","decision":"allow"}

: keep-alive
```

- Each event's `event` is its kind (`ingest`, `receipt`, `consent`, `pause`, `forget`, `catalog`, `routine`,
  `assistant`, `team`, `policy`) and its `data` is the bus event exactly as published. `policy` `{valid}`: the
  policy file became invalid (memoryd is locked) or valid again. The route adds nothing, and the bus
  refuses content keys (text, quotes, queries, window titles, URLs, titles, labels, details, notes), so no event carries
  content. The console reads the details through the routes above.
- `id` is `<boot>.<seq>`: `boot` is new every time memoryd starts, `seq` is the bus's sequence number.
- `hello` opens every connection; its id is where the stream starts. On reconnect, send the last id seen as
  `Last-Event-ID`. `resumed: true`: every event after it follows, none lost (memoryd keeps the last 500). `false` (a
  first connection, memoryd restarted, or more was missed than it keeps): treat everything as stale once.
- A `: keep-alive` comment follows `heartbeat_s` seconds without an event. A client that hears nothing for a few
  heartbeats should reconnect. When the client goes away its subscription is dropped at once; when memoryd shuts down,
  open streams end within a second.
- `401 {"error": "unauthorized"}` without the console token (an agent's token is refused too). `429` past 16 open
  streams.
- Authentication: a browser's `EventSource` cannot send headers, and the token must never sit in a URL. The console
  reads the stream with `fetch` and a stream reader, sending the same `Authorization` header as every other call (Tauri
  adds it; in the browser the dev proxy does) and its own `Last-Event-ID`. There is no second credential, such as a
  ticket, that could leak, expire or be replayed.
- Not announced (the console's status poll, every 30 s while the stream is live, covers them): capture health and
  recording state, CPU figures, an agent connected or revoked outside the console, a policy file reload that leaves it
  valid, a timed pause running out, and ingest passes that added nothing (including purges and expiry).

## Policy (read-only in v0)

`GET /v1/policy`

```json
{"version": 1, "sha256": "3f9a1c2b7d10", "path": "/…/policy.yaml",
 "purposes": [{"id": "coding_help", "description": "…", "requestable": true, "consent_scope": ["Screen text only", "…"]}],
 "grants": {"cursor": [{"purpose": "coding_help", "sources": ["screen"], "apps": ["Code", "…"], "sites": ["github.com"],
                        "lookback_hours": 168, "fields": ["time", "app", "text"], "max_items": 5, "max_chars": 1200,
                        "masked": ["EMAIL", "PHONE", "API_KEY", "CARD"], "scope": ["Screen text only", "…"]}]},
 "ingest": {"redact": ["API_KEY", "CARD"], "exclude": {"apps": ["1Password"], "window_globs": ["*incognito*"], "url_domains": []}}}
```

`scope` is a list of plain-English lines describing the grant. Show these lines to people instead of the raw fields.
The answer also has `valid`, `error` and `since`. While the file is invalid, `valid` is false with the error, and the
rest is the last valid file's content for reference (empty when memoryd started locked); none of it is in force then.
A grant that includes team content also has `team_items` (how many items teammates published one answer may include;
absent or 0 means none) and a scope line saying so; a grant of team content alone (the `team_context` purpose) has no
`sources`. See "Projects", below.

## Agents

`GET /v1/agents` (revoked agents are listed too, with `"status": "revoked"`)

```json
{"agents": [
  {"id": "cursor", "name": "Cursor", "status": "active", "created_at": "…Z",
   "grants": ["coding_help"],
   "temporary": [{"consent_id": "c_x1y2", "purpose": "coding_help", "expires_at": "…Z", "uses_left": null}],
   "last_request": {"seq": 7, "ts": "…Z", "decision": "allow", "purpose": "coding_help"}}
]}
```

Each agent also has `"kind"`: `agent` (an outside agent) or `memory_layer` (one of Memory Layer's own). The answer
also has `own_prefixes`: the id prefixes memoryd reserves for its own agents (`["workflow_", "ml_"]`).

`POST /v1/agents` body `{"id": "claude_code", "name": "Claude Code"}` (id: lowercase letters, digits and `_`, starting with a letter, 2–41 characters; not a [reserved id](#memory-layers-own-agents)) → `{"id", "name", "token", "snippets": {"claude_code": "<shell command>", "cursor": {…json…}, "claude_desktop": {…json…}}}`.
The token is returned once. Calling it again for an existing id rotates the token.

`DELETE /v1/agents/{id}` → `{"revoked": true}`

### Memory Layer's own agents

memoryd registers its own agents (the nine built-in routines: the four workflow agents, the assistant, the automation
finder, the skill learner and the two team agents; and each approved automation) as ordinary clients under reserved
ids: every id starting with `workflow_` or `ml_` (`memoryd/own_agents.py` holds the rule; a new internal agent takes
an id under a reserved prefix). They are `"kind": "memory_layer"` in `/v1/agents` (with `"status": "revoked"` between runs: each run mints its
own token and revokes it when it ends), left out of `agents` in `/v1/status` and of Home, and an
outside agent cannot be connected under a reserved id or as `owner` (400). Receipts of the owner's own actions (Forget,
drafting) have `client_id: "owner"`.

## Consent

An agent that asks for a purpose it has no standing grant for gets `consent_pending` instead of a flat denial, but only if
the purpose is *requestable* (it has a `consent_grant` template in policy.yaml). The user approves or denies in the console;
the agent retries.

`GET /v1/consent?status=pending` (or `status=all`, default `pending`) →

```json
{"consent": [
  {"id": "c_x1y2", "client_id": "claude_desktop", "agent_name": "Claude Desktop",
   "purpose": "coding_help", "purpose_description": "Help with code, terminals and developer docs",
   "status": "pending", "requested_at": "…Z", "request_expires_at": "…Z", "requests": 2,
   "decided_at": null, "duration": null, "expires_at": null, "uses_left": null,
   "scope": ["Screen text only", "Apps: Code, Cursor, Terminal, iTerm2", "Last 24 hours", "Up to 3 snippets, 800 characters", "Masks emails, phone numbers, keys and card numbers"],
   "reason": "I need your terminal output to debug the failing deploy"}
]}
```

`status` is one of `pending`, `approved`, `denied`, `expired`, `revoked` or `used`. `reason` is the agent's own
one-line reason from `request_access` (at most 200 characters, control characters removed), or `null`. It is
untrusted text: show it as a quote.

`POST /v1/consent/{id}/approve` body `{"duration": "once" | "1h" | "today" | "7d"}` → the updated consent.
- `once` allows one search, and expires after an hour if unused.
- `today` lasts until local midnight.

`POST /v1/consent/{id}/deny` → the updated consent. The agent is told `consent_denied` for the next hour.

`POST /v1/consent/{id}/revoke` → ends an approved consent early.

`GET /v1/consent/{id}/preview?q=webhook%20deploy` → a lens result (below) for the scope the user is being asked to approve.

## Receipts

`GET /v1/receipts?limit=100&agent=cursor&decision=allow` → `{"receipts": [ … newest first … ]}`. More filters, all optional:

- `who=agent|memory_layer|owner`: outside agents, Memory Layer's own agents, or the owner's own actions (400 otherwise).
- `workflow=<id>`: receipts about one workflow: an agent's `get_workflow` of it (`derived_from.workflow`), the workflow
  agents' publish of it (`derived_from.workflow_id`) and the owner's drafts from it (`workflow_id`). `find_workflows`
  receipts do not name workflows.
- `consent=<id>`: the request that filed a consent (`consent_id`) and every read made under it (`grant: "consent:<id>"`).
- `tool=<name>`.

`GET /v1/receipts/{seq}` → one receipt, or 404.

A receipt:

```json
{"seq": 3, "ts": "2026-12-02T23:31:05Z", "tool": "search_memory", "client_id": "cursor", "purpose": "coding_help",
 "decision": "allow", "reason": "granted", "grant": "policy", "retrieval": "index",
 "scope": {"from": "…Z", "to": "…Z"},
 "released": [{"ref": "frame:3", "ts": "…Z", "chars": 112}],
 "masked": {"EMAIL": 1}, "withheld": {"count": 4, "by_reason": {"app_not_allowed": 3, "site_not_allowed": 1}},
 "budget": {"items": "5/5", "chars": "640/1200"}, "latency_ms": 3.1,
 "query_sha256": "…", "policy_version": 1, "policy_sha256": "3f9a1c2b7d10",
 "prev_hash": "…", "record_hash": "…"}
```

- `decision` is `allow`, `deny`, `pending` (consent requested) or `error`.
- `grant` is `policy` (a standing grant) or `consent:<id>` (a temporary grant the user approved).
- `reason` on an `allow` is `granted` (standing grant) or `consented` (approved consent).
- `pending` receipts carry `consent_id`.
- Every MCP call leaves exactly one receipt, and every one carries `tool`, `client_id`, `policy_version`,
  `policy_sha256`, `decision`, `reason`, `released` and `latency_ms` (plus `purpose` and `query_sha256` when the tool
  takes them).
- Only `allow` receipts of the reading tools carry `retrieval`, `scope`, `masked`, `withheld` and `budget`; `grant` is
  on every receipt written after access was granted (an `allow`, or an `error` such as `memory_unavailable`). On
  `deny`, `pending` and `my_access` receipts these fields are absent: treat them as empty.
- `released` lists every moment the answer drew on: `ref` is the same `ref` that `/v1/search` returns (e.g. `frame:12`,
  `ax:3`, `audio:7`), `chars` is every character released from that moment (its text and any app, window title, URL
  or speaker the grant releases, all masked), 0 for a moment cited without any of its text. `budget.chars` is their sum
  plus anything derived (a workflow title, a summary's app names), against the grant's `max_chars`.
- `masked` counts each kind masked in what was released (in any field), not in what was read and left out.
- Answers are made of whole entries (a moment, an app, a session, a text, a workflow step): each carries every field the
  grant releases for it, or is left out. A field the grant does not release is absent, never `null`, and a section
  that needs one is left out (`activity_summary` has no `windows` without window titles, no `speakers` without
  speakers). When the budget leaves entries out, the answer has `truncated: true` and the receipt
  `budget.truncated: true` (also set when more matched than the item cap). `activity_summary` spends the budget on its
  outline first (apps, then sessions with their apps and case ids), then windows, key texts, audio and snippets;
  its sessions carry no text of their own (key texts do).
- A call naming a tool the agent's MCP server does not list (an internal tool, or no tool at all) runs nothing and gets
  MCP's unknown-tool error, but leaves a receipt: `decision: deny`, `reason: unknown_tool`, `tool` the registered
  tool's name or `unknown` (the agent's own string is never stored).
- `withheld.at_least: true` means counting stopped at a cap, so the count is a lower bound. It is absent otherwise.
- `cut_short: {"kept": "newest" | "oldest", "cutoff": "…Z"}` means the time window held more moments than one read
  covers (20,000; the lens classifies 5,000), so nothing before (`newest`) or after (`oldest`) `cutoff` was read. The
  agent's answer carries the same field with a `note` to narrow the window. Absent when the whole window was read.
- `workflow_workspace` receipts carry `action` (and `draft_id` or `workflow_id` when the call named one), `grant`,
  `masked`, and in `released` every moment the answer cites (a draft's or workflow's evidence), with the size of the
  quote released from it. The workspace is the agents' own working state, so it is not charged to a budget.
- `get_context` receipts are one per call, like any reading tool. `released` lists every moment the answer drew on
  once (whichever parts drew on it, with all their characters); `derived_from.parts` breaks it down by part, in answer
  order: `{"workflows": {"items", "chars", "truncated", "released": [{"ref", "chars"}], "catalog_revision", "workflows":
  [ids released], "matched", "not_reviewed"?, "outside_scope"?}, "recent": {"items", "chars", "truncated", "released",
  "matched"}, "memory": {…}}`. The parts' `chars` add up to `budget.chars`. `withheld` counts moments only (the memory
  part's search over the whole window); held-back workflows are counted under their part, never named. The task is
  hashed into `query_sha256`, never stored.
- `team_context` receipts list each team item released as `{"ref": "team:<item id>@v<version>", "ts": <when it was
  published>, "author": <its author's member id>, "kind", "chars"}`, never its text. In a `get_context` receipt the
  `team` part's breakdown adds `matched` and `team_items` (the ids released).
- `my_access` calls leave receipts too: `tool` is `my_access` and `released` is empty.
- Receipts never contain the query text or the released text.

`GET /v1/receipts/verify` → `{"ok": true, "count": 9, "first_bad_seq": null, "detail": "", "head": "<record_hash of the last receipt>"}`

## Search (the owner's own memory)

`GET /v1/moments?refs=frame:3,ax:7` → `{"moments": {"frame:3": {"id": 12, "ref": "frame:3", "ts": "…Z"}}}`: where each
reference (from a receipt or a workflow) is in memory now. A ref merged into another moment resolves to that moment; a ref
memory no longer holds (forgotten, excluded or expired) is left out. At most 500 refs.

`GET /v1/search?q=webhook&source=screen&app=Code&from=…Z&to=…Z&limit=50&offset=0` (`limit` up to 2000)

```json
{"total": 7, "results": [
  {"id": 3, "ref": "ax:3", "ts": "…Z", "source": "screen", "app": "Code", "window": "stripe.py — orbit-api",
   "url": null, "domain": null, "speaker": null, "text_source": "accessibility", "text": "event = stripe.Webhook…"}
]}
```

- With `q`, any of its words can match (stop words are dropped, at most six words) and results are ranked by relevance.
- Without `q`, results are moments in the time range, newest first. Use this for the timeline.
- The text is shown as stored: secrets and card numbers are already masked at ingest, and excluded apps are never stored.

## Lens: see as an agent (dry run, no receipt)

`POST /v1/lens` body
`{"agent": "cursor", "purpose": "coding_help", "q": "webhook deploy", "time_range": null, "from": "…Z", "to": "…Z"}`

- `q` is optional.
- `from` and `to` are the timeline's view window. They are optional and default to the scope's own window.
- `time_range` is what the agent would pass: `last_hour`, `today`, `last_24h` or `last_7d`.

```json
{"decision": "allow", "reason": "granted", "grant_source": "policy",
 "scope": {"lines": ["Screen text only", "Apps: Code, Cursor, Google Chrome, iTerm2, Terminal", "Sites: github.com, …",
                     "Hides windows matching *gmail*, *bank*, …", "Last 7 days", "Up to 5 snippets, 1200 characters",
                     "Releases time, app, text", "Masks emails, phone numbers, keys and card numbers"],
           "from": "…Z", "to": "…Z", "fields": ["time", "app", "text"], "max_items": 5, "max_chars": 1200,
           "masked": ["EMAIL", "PHONE", "API_KEY", "CARD"]},
 "items": [{"time": "…Z", "app": "Terminal", "text": "stripe.error.SignatureVerificationError: …"}],
 "note": "More moments matched, but they are outside your access for this purpose.",
 "counts": {"visible": 9, "hidden": 7, "hidden_by_reason": {"app_not_allowed": 5, "source_not_allowed": 2}},
 "moments": [{"id": 1, "visible": false, "reason": "app_not_allowed"}, {"id": 3, "visible": true, "reason": null}]}
```

- `items` and `note` are exactly what the agent would receive for `q` (the same search and the same release: fields,
  masking and budget). Both are empty or `null` without `q`.
- `moments` covers every stored moment in the view window (the newest 5,000). Each is marked visible or hidden, with
  the reason, for the timeline overlay. When the window holds more, `cut_short: {"kept": "newest", "cutoff": "…Z"}`
  says where the overlay stops; it is absent otherwise.
- `decision` is `allow`, `would_ask` or `deny`. With `would_ask` (reason `consent_required`, `grant_source` `consent_template`), the agent has no grant but could request one; the preview then uses the scope it would be asked for.
- `deny` returns `{"decision": "deny", "reason": "...", "message": "..."}` only.

- An unknown or revoked agent returns `200` with `{"decision": "deny", "reason": "unknown_client"}`.
- Other `deny` reasons: `policy_invalid` (the policy file is invalid, so every agent is refused; checked right after
  `unknown_client`), `purpose_unknown`, `purpose_not_granted`, `consent_denied`.
- The lens ignores pause: it shows what the agent would get once you resume.
- `grant_source` is `policy`, `consent:<id>` (an approved consent, or the request being previewed) or `consent_template`.
- A preview without `q` returns no `items`. Use `counts` and `moments` to show what is visible.

Hidden reasons (`excluded` only shows for a moment stored before a new exclusion rule, until the next ingest pass purges it):
- `excluded`
- `source_not_allowed`
- `outside_time_window`
- `app_not_allowed`
- `site_not_allowed`
- `window_denied`

## Frames (the screenshot behind a moment; the owner only)

Pixels are shown to the owner only (promise 5). A screenshot cannot be masked the way text can, so a frame is never an
MCP tool or part of one, never sent to a model (the workflow agents, skill drafting) and never part of a team share.
These two routes are the only way to a frame, and they need the console token. The console never talks to the capture
service: memoryd fetches the frame on the owner's behalf (`memoryd/frames.py`).

`GET /v1/frames/{ref}` (the image) and `GET /v1/frames/{ref}/thumbnail?width=384` (`width` 64 to 1920), where `ref` is
a moment reference (`frame:12`, `ax:12`; URL-encoded or not). memoryd answers with pixels only when:

- the reference resolves to a moment memory still holds (a merged grab's reference resolves to the moment it joined, and
  shows that moment's frame); a forgotten, excluded or expired moment's frame is refused even while the capture service
  still has it, and a moment a new exclusion or the retention cutoff now covers is refused before the next ingest pass
  purges it. This is checked again after the fetch, in case a Forget ran meanwhile;
- the capture service's own metadata for the frame names exactly the moment's time (frame ids can be reused after the
  capture service switches databases);
- the capture service sends the frame's own pixels (memoryd always asks with `fallback=false`) as JPEG, PNG or WebP, at
  most 16 MB (4 MB for a thumbnail). The sandbox's sample frames are SVG drawings of shapes and text only; memoryd
  accepts SVG only in the sandbox (`memoryd dev`) and refuses one with anything else in it.

`200`: the image, with `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy:
same-origin` and `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`. memoryd keeps no
copy (no disk or memory cache), so there is nothing for Forget to reach. Otherwise `{"error", "code"}`, also `no-store`:

| Status | `code` | Meaning (what the console shows) |
| --- | --- | --- |
| 401 | (none) | no console token, or another token (an agent's) |
| 400 | `bad_ref`, `bad_width` | not a moment reference; width outside 64 to 1920 |
| 404 | `no_moment` | memory no longer holds this moment (or never did), or your rules now exclude it |
| 404 | `no_frame` | an audio or input moment: heard or typed, not seen |
| 404 | `frame_mismatch` | the capture service's frame with this id is from another time |
| 404 | `frame_unavailable` | the capture service no longer has the frame |
| 503 | `privacy_pending` | still being checked for private content (the capture service's own image privacy check); ask again later |
| 502 | `capture_error` | the capture service is unreachable, refused, or sent something that is not an accepted image |

No receipt is written: these are the owner's own reads, like `/v1/search`.

## Workflows (the catalog the workflow agents keep)

The catalog lives in `~/.memorylayer/workflows/catalog.json` (mode 0600, written atomically with a backup of the
previous version; if the main file is damaged, reads fall back to the backup). Memory Layer's workflow agents publish to
it; the owner reviews, edits and corrects it here. Every saved change publishes a `catalog` event (`{"revision"}`, no
content) on the event stream, so the console does not need to poll.

The catalog holds references, not memory: the agents' own prose, short verified quotes, and for each piece of evidence
only `{"timestamp", "app", "source", "ref"}`. Excerpts and window titles are not stored; they are rendered from
memory.sqlite when the record is read, under the reader's access, so anything memory no longer holds is not shown. A
catalog written by an older version is converted on load (main file, versions and backup) and the old copy is not kept.

`GET /v1/workflows?q=refund&archived=1` (both optional)

```json
{"revision": 4, "checkedThrough": "…Z", "analyzedAt": "…Z", "archivedCount": 0,
 "workflows": [{"id": "wf-…", "title": "Handle a refund request", "description": "…", "trigger": "…", "outcome": "…",
   "frequency": "Observed on 3 captured days", "repetitions": 3, "apps": ["Google Chrome", "Slack"], "people": [],
   "quality": {"grade": "strong|good|limited", "reasons": ["…"], …}, "evidenceStatus": "supported-steps|candidate",
   "stageCount": 4, "stagesWithProcedure": 4, "averageMinutes": 5.8, "timedRuns": 4, "openQuestions": 1,
   "reviewStatus": "unreviewed|needs_edits|reviewed", "archived": false, "userEdited": false, "revision": 1,
   "reviewReset": null | {"reason": "changed|evidence_deleted", "note": "Changed since your review", "at", "revision",
                          "reviewedRevision"?},
   "evidenceDeleted": null | {"count": 3, "at"}, "evidenceExpired": null | {"count": 2, "at"},
   "textRemoved": null | {"at", "reason", "fields": […], "renamed": […]}, "userEditedAt": "…Z" | null,
   "sharing": {"shared": false, "reason": "unreviewed|needs_edits|archived" | null},
   "variables": 2, "variableSuggestions": 1, …}]}
```

- `sharing` says whether outside agents can be given the workflow at all, by the rule the gate applies (reviewed and
  not archived), and why not. Even when shared, each agent gets only what its own access covers (see below).

- `reviewReset` explains why a workflow the owner reviewed is no longer `reviewed`: `changed` when an agent published a
  change to its title, summary, steps, procedure or other prose (an unchanged publish keeps `reviewed`; a `needs_edits`
  workflow keeps its status but gets the note), `evidence_deleted` when Forget or a new exclusion removed moments it
  cited. The owner's own edits never reset a review. Setting `review_status` clears it.
- `evidenceDeleted` and `evidenceExpired` count the references the workflow lost, and when.
- `textRemoved` says which fields lost text, or were renamed, because they repeated deleted evidence (see
  [When evidence goes](#when-evidence-goes)).

`GET /v1/workflows/{id}`: `{"workflow": <the full record>, "versions": [{"revision", "savedAt", "by"}], "skill": <draft>|null,
"guide": <draft>|null, "sharing": {"shared", "reason", "steps": [true, false, …]}}`. `sharing.steps[i]` is false for a step
that can never be released: one with no cited moment that memory still holds (its evidence was deleted or expired). A record has `stages[]` (`name`, `description`, `procedure[]` of `{kind: action|input|output|decision|check,
text, quote, timestamp, app, ref}`, `evidence[]`, `openQuestions`, `observedDays`), `timing` (`averageMinutes`, `minMinutes`,
`maxMinutes`, `runs[]` of verified start and end quotes), `variations`, `handoffs`, `bottlenecks`, `limitations`,
`captureSequence`, the owner's `userEdits` and `userCorrection`, and `variables`, `variableSuggestions` and
`dismissedVariables` (see [Variables](#variables-inputs-and-outputs)).

- `evidence[]` items get `detail` (the moment's text as stored, so already masked at ingest), `window` and `speaker`
  rendered at read time. A reference memory no longer holds is left out; a quote whose moment is gone is dropped and the
  item gets `sourceUnavailable: true`; `captureSequence` is empty if any of its moments is gone.
- An item whose moment expired under retention keeps its `text` without a `quote`, marked `expired: true`.
- A stage marked `evidenceDeleted: true` lost all its evidence to Forget or an exclusion; `evidenceExpired: true`, to
  retention. Neither kind of stage is shown to outside agents.
- The edit, correct and markdown routes, and drafting, use the same rendered record.

- `POST /v1/workflows/{id}/edit` `{"expected_revision", "title"?, "description"?, "trigger"?, "outcome"?, "stages"?,
  "archived"?, "review_status"?, "review_note"?, "restore_revision"?, "frame_layout"?}`. A stale `expected_revision` is
  a 409. Edited fields are the owner's: the agents never overwrite them. Each edit keeps the previous version (10 per
  workflow).
- `frame_layout` `{"order": [ref, …], "hidden": [ref, …]}` (or `null` to clear) is the owner's choice of frames on the
  steps, stored as `frameLayout` on the record: references and order only, never pixels. A step's frames are the screen
  moments among its evidence (memoryd picks them; no agent sees a frame), shown in `order` (others after, in evidence
  order) minus `hidden`. It is keyed by reference, not by step, so it survives the agents renaming, reordering or
  rewriting steps; an agent's republish carries it over unchanged. References the workflow does not cite are dropped,
  at most 500 each. It changes no review status and is never part of what an agent, a model or a team share reads.
  Forget, a new exclusion and retention drop every reference that no longer resolves (record, versions and backup).
- `POST /v1/workflows/{id}/variables` `{"expected_revision", "action", …}` → `{"workflow": <the full record>}`: one
  change to the workflow's variables (below).
- `POST /v1/workflows/{id}/correct` `{"correction"?, "answers"?: [{"question", "answer"}]}`: notes and answers the agents
  must respect on their next pass.
- `GET /v1/workflows/{id}/markdown`: `{"markdown"}`.
- `POST /v1/workflows/{id}/draft` `{"kind": "skill"|"sop"}`: Claude drafts an agent skill or a step-by-step guide from the
  record alone (its claims and masked quotes, never excerpts). Each draft leaves a receipt (tool `draft_workflow`, client
  `owner`) with `kind`, `workflow_id`, `workflow_revision`, `model`, `sent_to_model`, `released` (every reference the
  workflow cites, with `chars` = the length of its quotes sent, plus the length of any variable example value that
  came from it) and `derived_from: {"workflow_id", "references", "quotes", "chars", "profile_chars"}` (and
  `"variables", "examples"` counts when the workflow has variables), never the text. It is written before the model call. When a recorded draft
  stands in for the model (the sandbox), the receipt has `reason: "recorded_draft"`, `sent_to_model: false`, an empty
  `released` and a `note` saying nothing was sent.
- `GET /v1/workflows/skill-targets` → `{"targets": ["/Users/…/.claude/skills", …]}`: the folders install-skill writes to on
  this machine, to show before the owner confirms.
- `POST /v1/workflows/{id}/install-skill` writes the skill into those folders: `~/.claude/skills` (and `~/.codex/skills`,
  `~/.cursor/skills` when those agents are installed); in the sandbox, into the sandbox's own folder.
- `GET /v1/workflows/day?day=2026-12-02`: `{"date", "moments", "sessions": [{"start", "end", "minutes", "apps", "moments",
  "workflow", "workflow_id", "first"}], "stars": [...]}`. An invalid `day` is a 400.
- `GET|POST /v1/workflows/stars`: starred sessions (`{"start", "end", "note"?}`, or `{"delete": id}`), examples the agents
  start from.
- `GET|POST /v1/workflows/profile`: `{"about"}`, the owner's words about their work; context for the agents, never evidence.

### Variables (inputs and outputs)

What changes from run to run (an order id, an amount, a refund id), so the map can be reused for the next run. The
workflow's text writes a variable by name in braces, `{Order}`, in place of one run's value, so every reader (the
console, Markdown, skill and guide drafts, outside agents, team projections) gets the reusable text. Variables are the
owner's alone; the workflow agents can only suggest them.

```json
"variables": [{"id": "v-…", "kind": "input|output", "name": "Order", "description": "…", "createdAt": "…Z",
  "suggested"?: true, "uses": ["trigger", "stages[0].procedure[1]"],
  "examples": [{"value": "A-1234", "field": "stages[0].procedure[1]", "appliedIn": ["stages[0].procedure[1]"],
                "sources": [{"ref": "…", "timestamp": "…Z"}]}]}],
"variableSuggestions": [{"id": "s-…", "kind", "name", "description",
  "examples": [{"value", "field", "sources": [{"ref", "timestamp"}]}]}],
"dismissedVariables": ["customer"]
```

- Field paths: `title`, `description`, `trigger`, `outcome`, `stages[i].name`, `stages[i].description`,
  `stages[i].procedure[j]` (zero-based). `uses` (computed on read) lists the fields whose text writes `{name}`.
- An example is captured text: `sources` are the moments it came from (the step's verified quotes that contain it,
  else any verified quote of the workflow that does, else every moment the step or workflow cites, marked `unquoted:
  true`, so forgetting any of them removes it; the console says so next to it). When memory no longer holds one, the
  owner's record shows the example without `value`, marked `sourceUnavailable: true`, and a suggestion with such an
  example is not shown.
- Limits: 40 variables per workflow, unique names (case-insensitive, 1 to 100 characters, no braces), descriptions up to
  1000 characters, 20 examples per variable, values up to 1000 characters, text fields up to 8000 characters.

Actions (each needs `expected_revision`; a stale one is a 409, a refused change a 400 with the reason):

- `create` `{"name", "kind", "description"?, "field", "value", "everywhere"?}`: `value` must be in that field's text as a
  whole value (not continuing a longer word, not inside a URL, a Markdown link, code or another `{reference}`); each
  such occurrence there, and with `everywhere` in every field, becomes `{name}`.
- `add_example` `{"variable_id", "field", "value", "everywhere"?}`: the same, for an existing variable.
- `update` `{"variable_id", "name"?, "kind"?, "description"?}`: a rename rewrites every `{old}` to `{new}`.
- `remove_example` `{"variable_id", "example": <index>}`: the text keeps its references.
- `apply` `{"variable_id"}`: writes `{name}` wherever an example value is in the text.
- `delete` `{"variable_id"}`: removes it and puts each replaced value back where it was replaced (the plain name where
  that is no longer known).
- `accept` `{"suggestion_id", "name"?, "kind"?, "description"?, "everywhere"?}`: the suggestion, edited or not, becomes
  the owner's variable with the examples whose moments memory still holds, written into the text of the steps those
  examples came from (or everywhere).
- `dismiss` `{"suggestion_id"}`: it goes, and its name is not suggested again.

Like an owner edit, each change keeps the previous version, leaves the review status alone and sets `userEditedAt`. A
field that gained or lost a reference is marked the owner's (`userEdits[field]`, a step's or item's `userEdited`, as
`"variables"`), so the agents never rewrite it; Forget still treats its words as the agents' (see
[When evidence goes](#when-evidence-goes)). Editing the steps (reorder, remove) moves the examples' field paths along.

The Deepen agent may propose variables when it publishes (`"variables": [{"kind", "name", "description", "examples":
[{"stage", "value"}]}]`). memoryd keeps a suggestion only if every example's value is found word for word (spacing aside)
in a verified quote of the stage it names, and drops it whole otherwise; it re-checks the stored ones on every publish,
drops names the owner already has or dismissed, and never lets an agent's publish change the owner's variables or
dismissed names. The publish receipt then carries `variableSuggestions: {"offered", "kept"}`.

Exports use the names: the Markdown export, the skill draft (its instructions) and the guide (`inputsAndOutputs:
[{"name", "kind", "description", "usedIn"}]`) gain an "Inputs and outputs" section. Only the owner's Markdown lists
example values; the drafting model is sent them (and the receipt charges them to their moments), but is asked to keep
the `{name}` references and never copy a value.

### The workflow agents

- `GET /v1/workflows/agents`: `{"settings": {"enabled", "model", "schedule_hours"}, "models", "running", "run": {"state":
  "queued|processing|complete|incomplete|failed", "current": {"task", "label"}, "activity": [{"at", "task", "label",
  "status"}], "runs": [{"task", "status", "calls"}], "changes", "error", "error_code", "driver", "model"}, "cycle",
  "ready", "drafts": [{"id", "status", "assignee", "title", "history", "rejections", "workflowId"}], "sample": {"made",
  "model"} | null}`. Activity labels never contain memory content. `sample` (sandbox only, else null) says how the run
  the sandbox replays was made, read from its fixture's `made` field: `{"made": "recorded" | "by_hand", "model": "opus" |
  null}`. The console calls a replay "recorded" only when its fixture says `made: "recorded"`, and "sample run"
  otherwise; the same `sample` (or `samples`) field is on the Skills, Automations and Team reads below.
- `POST /v1/workflows/agents/run`, `/stop`, `/settings` `{"enabled"?, "model"?: sonnet|opus|haiku, "schedule_hours"?}`.
  Turning updates off stops a running cycle and revokes the four agents' tokens. `run` while another routine holds
  the model slot is a 400 naming it (see [Routines](#routines-memory-layers-own-agents)).
- The four agents are routines of the group `workflows`: `enabled`, `model` and `schedule_hours` are that group's
  switch, model and schedule (`every <n>h`), stored once in `routines/settings.json`; `run` is the group's last cycle,
  kept in the routines' log (`routines/runs.json`, which replaced `workflows/last-run.json`).
- Sandbox only: `POST /v1/demo/workflows/replay` `{"pace"}` replays the recorded run (a real run of the agents, recorded
  from Claude Opus: `fixtures/workflow_run/sample_week.json`, `made: "recorded"`); `POST /v1/demo/workflows/record`
  `{"model"}` runs the real agents from an empty catalog and records it (`memoryd workflows record`).

Each agent is its own client (`workflow_discover`, `workflow_deepen`, `workflow_review`, `workflow_maintain`) with a
standing `workflow_mapping` grant equal to the consent scope, so every read is scoped, masked and receipted like any
agent's, and writes go through `workflow_workspace` (receipted with the action and, on publish, `derived_from:
{"verified_references", "workflow_id"}`). Their `context` reads re-check every reference against memory and their scope,
so a draft quote whose moment is gone or out of scope comes back without its text (`quoteWithheld`).

Outside agents reach the catalog only through `find_workflows`, `get_workflow` and the workflow labels in
`reconstruct_day`, and only workflows the owner has marked `reviewed`. Others are never named: the receipt counts them
under `withheld.by_reason.not_reviewed` (on `reconstruct_day`, whose `withheld` counts moments, under
`derived_from.workflows_not_reviewed` instead) and `find_workflows` adds a note that some workflows are shared only after review.
The workflow agents themselves still see every workflow. Of the reviewed ones, a workflow whose cited moments are all
inside the agent's scope is released in full; one with only some inside releases just those steps, without its title
or summary; one with none is withheld. Steps whose evidence was deleted or expired are never released, and an expired
quote is never released. Receipts add `derived_from: {"catalog_revision", "workflows", "released"}` and list each quote
released as evidence. A workflow released in full with detail (`get_workflow`) carries the owner's `variables: [{"name",
"kind", "description"?, "used_in", "examples"?}]`, each variable one whole entry: `examples` is there exactly when the
grant releases `text`, holding only values whose moments are all inside the agent's scope (possibly none), masked,
charged to the budget and listed on the receipt like quotes (each value's characters on its first moment, the others
cited at 0). A variable that does not fit the budget is left out and the answer is `truncated`. A partial workflow
carries no variables, and the agents' suggestions are never released.

### When evidence goes

Forget, a new exclusion rule and retention all remove moments from memory; the catalog follows in the same call or
ingest pass, in the main file, every saved version, the backup and the agents' workspace.

- **Forget and new exclusions** (the evidence should never have existed): quotes and references to the removed moments
  are deleted; a procedure item resting on one is deleted; timing runs that started or ended on one are dropped and the
  timings recomputed. A step left with no evidence stays visible to the owner marked `evidenceDeleted` and is not
  released. A workflow that lost any cited moment goes back to `unreviewed` (`reviewReset.reason: "evidence_deleted"`),
  is flagged for the Maintain agent to rewrite, and gets a limitation note. A workflow left with no evidence at all is
  deleted with its versions. Drafts citing a removed moment lose their payload and are closed; the agents' notes that
  mention or could cover the removed time are replaced or dropped. An exclusion also stops a running agent update.
- **What the prose repeats** (Forget and new exclusions only). The agents' text can repeat what a removed moment said
  without citing it, so:
  - a record that lost a cited moment loses the agents' uncited observations too: `variations`, `handoffs`,
    `openQuestions` (the workflow's and each step's) and the agents' `limitations`; memoryd's own notes stay.
  - every agent-written string left in every record (title, description, trigger, outcome, step names and descriptions,
    step details, timing summaries, bottlenecks, `people`, `teams`) is checked for distinctive tokens: identifiers
    (anything with a digit, or a capitalized word of 4 or more letters) taken from the removed quotes and, for Forget,
    from the text, window titles and URLs of every moment in the range, that no moment memory still holds (outside
    the range) and no quote that stays contains. Only what the removed moments alone held goes: a word memory still
    holds elsewhere is not forgotten content. A list item or step detail holding one is removed, an optional text is
    blanked, and a required name is replaced: the title by `Untitled workflow`, a step name by `Step <n>`. Draft
    payloads that repeat one are emptied like drafts that cite a removed moment.
  - the record gets `textRemoved: {"at", "reason": "forget|excluded", "fields": ["description", "variations",
    "stages[1].procedure", …], "renamed": ["title", "stages[3].name"]}` (field paths only), `needsWorkflowReview`, and a
    limitation note when text was blanked or renamed. Its review status is unchanged unless it also lost a cited moment.
  - the owner's own words are never touched: fields the owner edited, `userCorrection`, the review note and the profile.
    A field marked the owner's only because a variable was made in it (`"variables"`) is still the agents' text and
    is checked like the rest (its `{name}` references aside).
  - variables: an example whose moment was removed, or whose value repeats a removed token, is deleted (in the main
    file, every saved version and the backup), and a removed value's identifiers join the distinctive tokens above; the
    variable keeps its name and description. A suggestion with such an example, or whose name or description repeats a
    removed token, is deleted whole, and a dismissed name that does is dropped.

  For this, the workflows store runs before the index during Forget: it reads the moments in the range before they are
  deleted. Stores are isolated, so the index still always runs and records the range.
- **Retention**: quotes and references to expired moments go, but the prose, the step structure and the timing numbers
  stay. A reviewed workflow stays reviewed and released, marked `evidenceExpired`; its quality grade is recomputed. A
  step whose evidence has all expired is kept for the owner but not released, so a workflow whose every step expired
  has nothing left to release. Variable examples and suggestions whose moments expired are deleted; the variables keep
  their names, descriptions and references.

### Voice answers (the owner speaks instead of typing)

The questions panel's "Answer with voice" records in the console (the browser's own recorder, at most 120 seconds; the
microphone is asked for only when the owner starts a recording and released when it stops), sends the recording
here, and memoryd has the capture service on this Mac transcribe it. A second request maps the transcript onto the
workflow's open questions with one model call (`ask`, Claude Haiku unless the request names another model), and memoryd
keeps only the answers it can check. Nothing is saved: the console puts the answers in the question boxes, marked
"Filled from voice" with the words they came from and Undo, and the owner's Save sends them through `correct` like
typed answers. memoryd keeps no store for any of it; the transcript lives in the console window until Save or Discard.
Code: `memoryd/voice.py`.

`GET /v1/voice` → what the console shows before the first recording:

```json
{"available": true, "sample": false, "engine": {"name": "whisper-tiny", "local": true}, "notice": "Your recording goes …",
 "problem": null, "code": null, "model": "haiku", "limits": {"seconds": 120, "bytes": 8388608, "transcript_chars": 24000}}
```

- `engine` is read from the capture service's own settings file (`<home>/capture/store.bin`, its
  `settings.audioTranscriptionEngine`; nothing else in it is used): `local: true` for its on-device engines (whisper,
  parakeet, qwen3-asr, or an OpenAI-compatible server on 127.0.0.1), `false` for a cloud engine, `null` with `why` when
  memoryd cannot tell (no settings file, an encrypted one, an engine it does not know). `notice` says so in words.
- `available: false` with `problem` (and `code`) when voice cannot work: `cloud_engine` (memoryd never sends a
  recording to a capture service that transcribes in the cloud), `no_transcription` (transcription turned off, or the
  capture service has no transcription route; checked by calling it with no file, so nothing is sent).
- In the sandbox, `sample: true`: the sample capture service answers every recording with the same invented transcript.

`POST /v1/voice/transcribe?workflow=<id>` with the recording as the body (`Content-Type: audio/webm|ogg|mp4|mpeg|wav|flac`,
codec parameters allowed) → `{"transcript", "chars", "sample", "engine"}`. The recording is read into memory up to
`limits.bytes` (8 MB; a larger upload is a `413` with code `too_large` and nothing is sent), handed to the capture
service's `POST /v1/audio/transcriptions` as a multipart `file`, and dropped; memoryd never writes it to disk. Before it
is sent, one receipt (tool `voice_transcribe`, client `owner`) records `audio: {"bytes", "type"}`, `engine` and
`workflow_id`, never what was said. Errors are `{"error", "code"}`: `bad_type` 415, `empty` 400, `cloud_engine` 400,
`no_transcription` 503 (no route, or the engine is not ready), `capture_unreachable` 502, `capture_key` 502,
`transcription_failed` 502/504, `transcript_too_long` 400 (over 24,000 characters).

`POST /v1/workflows/{id}/voice/fill` `{"transcript", "questions"?, "model"?}` → `{"answers": [{"question", "answer",
"quote"}], "offered", "dropped": {"total", "reasons": {…}}, "questions", "masked", "recorded", "model", "receipt_id"}`.

- `questions` limits the fill to some of the workflow's open questions (the console leaves out those the owner typed an
  answer to); anything that is not one of the workflow's own open questions (`openQuestions`, as the panel shows them)
  is not sent.
- The transcript is masked with the policy's `ingest.redact` types before the model sees it, like memory (`masked`
  counts what was masked).
- memoryd keeps an answer only if its `question` is one of the questions sent and its `quote` is in the transcript as
  sent (spacing, letter case and curly quotes aside, whole words only); at most one answer per question. Everything
  else is dropped and counted under `dropped.reasons`: `not_an_open_question`, `quote_not_in_transcript`, `duplicate`,
  `empty_answer`, `malformed`, `too_many`. A kept answer's `quote` is the transcript's own words.
- `ask` writes the receipt before the model starts (tool `voice_fill`, client `owner`, `workflow_id`,
  `workflow_revision`, `model`, `sent_to_model: true`): `released` lists every moment the workflow cites (its questions
  are the agents' prose, written from them) at 0 characters, since no quote is sent, and `derived_from: {"workflow_id",
  "references", "questions", "question_chars", "transcript_chars", "masked", "chars"}` gives the sizes sent. No text. A
  failed model call is a `502` with code `fill_failed`; its receipt stays, since the text had left.
- In the sandbox, the sample transcript filled into the workflow it was written for uses the sample fill (written by hand)
  (`fixtures/voice_sample.json`): `recorded: true` and `sample: {"made": "by_hand", "model": null}` (from the fixture;
  null elsewhere), and the receipt has `reason: "recorded_fill"`, `sent_to_model:
  false`, an empty `released` and a `note` saying nothing was sent (the field and reason keep their older names; the
  fill was not recorded from a model). The sample fill proposes three answers; one quote
  is deliberately not in the transcript, so the sandbox shows memoryd dropping it.

## Routines (Memory Layer's own agents)

A routine is one of Memory Layer's own agents, declared once in a markdown file and run one way (`memoryd/routines/`).
Nine routines are built in (`memoryd/routines/builtin/<id>/routine.md`): the four workflow agents (group `workflows`),
`assistant`, `automate`, `skill-learner`, `team-learn` and `team-digest`. An automation the owner approves is a routine
of its own, in `<home>/routines/<id>/routine.md` (see [Automations](#automations-automate-my-work)).

`GET /v1/routines` returns everything the routines screen shows, so the screen needs no call per routine:

```json
{"routines": [
  {"id": "workflow-discover", "name": "Workflow agent: Discover", "description": "…", "client_id": "workflow_discover",
   "purpose": "workflow_mapping", "tools": ["activity_summary", "recent_activity", "search_memory", "workflow_workspace"],
   "timeout_s": 900, "on_by_default": false, "group": "workflows", "origin": "builtin", "prompt_files": ["…"],
   "switch": "workflows", "on": false, "model": "sonnet", "default_model": "sonnet",
   "schedule": "every 24h", "default_schedule": "every 24h", "next_due": null,
   "state": "idle", "group_running": false,
   "last_run": {"id", "trigger", "state": "finished", "started_at", "finished_at", "calls": 13, "note": "…",
                "cost": {"duration_ms", "duration_api_ms", "turns", "input_tokens", "output_tokens", "cache_read_tokens",
                         "cache_write_tokens", "usd"}, "error": null, "model": "sonnet", "driver": "claude-code", "cycle": "…"},
   "recent": [<the last 5 runs, newest first, in the same shape>]}],
 "refused": [{"path", "id", "reason"}], "running": "workflows" | "<routine id>" | null, "paused": false, "locked": false,
 "models": {…}}
```

- `state`: `running` while a run of this routine is in progress, else `idle`. A run's `state` is `running`, then how it
  ended: `finished`, `failed`, `timed_out` or `stopped`. `cost` holds only what Claude Code reported (none for replay
  or scripted runs); `usd` is Claude Code's own estimate. `note` is the closing text, at most 400 characters.
- `switch` is the key the owner's choice is stored under: the routine's id, or its group's name. A group (the four
  workflow agents) is switched, scheduled and modelled as one; its runner decides which member goes next.
- `refused` lists routine files that were not loaded, with the reason (an outside agent's client id, an unknown tool, a
  tool its client may not call, an unknown purpose or field, a prompt file outside its folder). Nothing of a refused
  file is loaded.
- `running` is what holds the one model-using slot (see below). `locked`: the policy file is invalid, so nothing
  starts.

`GET /v1/routines/{id}` → the same, plus `prompt` (exactly what the model is sent as its system prompt) and `runs`
(the last 10, newest first, each with `activity`: `[{"at", "label", "status": "running|error", "detail"?}]`). Labels name
at most a search query or a draft title, in curly quotes; Forget turns them into their content-free form.

`POST /v1/routines/{id}/start` → the routine's view. A grouped routine starts its group's cycle (for `workflows`, the
same as `POST /v1/workflows/agents/run`). 400 while another run holds the slot, naming it. 404 for an unknown id.
A start the board refuses is `{"error", "code"}` (see "One check" below).

`POST /v1/routines/{id}/stop` → the view, once the run has ended (a grouped routine stops its group's cycle).

`POST /v1/routines/{id}/switch` `{"on": true|false}` → the view. 400 unless `on` is a boolean. A switch-on the board
refuses is `{"error", "code"}`.

What the switch means, and how runs are queued:

- **On** means the routine may run by itself on its schedule. A routine that is off runs only when the owner starts it.
  A routine that is off by default stays off until the owner turns it on. **Off** stops what runs under the switch now
  and revokes its clients' tokens.
- **Tokens.** Every run mints its client's token for that run and for the routine's `tools` alone, and revokes it when
  the run ends, however it ends. memoryd enforces the list itself: `/mcp` lists only those tools for that token, and a
  call to any other (even one the client id could otherwise call) is refused as a tool the server does not list, with a
  deny receipt (reason `unknown_tool`), on every path into the tools. When memoryd starts, every routine's client is
  revoked, so a run memoryd did not see to its end leaves no working token.
- **One at a time.** A run that may use a model holds the one slot for its whole length (a group for its whole cycle).
  There is no stored queue: once a minute the scheduler starts, among the switched-on routines and groups that are due,
  the one started least recently, if the slot is free and memory is not paused. The others are still due a minute later.
  An owner's start while the slot is taken is refused (400) rather than queued unseen.
- **One check.** Every start (the schedule, these routes, a feature's own route or button) and every switch-on passes
  `Routines.check` (`memoryd/routines/board.py`), whatever the route. Nothing starts while memory is paused (409
  `paused`) or the policy file is invalid (423 `policy_invalid`). A feature adds its own rules, and its code passes
  `via` (the feature's name) so they can tell its own route from the general ones: the assistant starts only from a
  question in its panel (`question_only`) while it is switched on (`off`), and is switched on only in its panel, after
  its disclosure (`disclosure`); an automation whose access the owner ended stays off (`access_ended`); the two team
  agents start only from what the owner picked (`needs_item`). All of these are 409.
- **Events.** `routine` events signal every change: `{routine: <id>, state: running|finished|failed|timed_out|stopped}`
  for a run, `{routine: <switch>, state: on|off}` for a switch, and `{routine: "workflows", state: <cycle state>}` when
  the workflow cycle starts and ends. Read the details here.
- **Forget.** The routines' log (`routines/runs.json`) is a registered store. Forget, and a new exclusion, scrub every
  routine's whole log, not only the runs inside the forgotten range (a label or a closing note does not say which
  moments it came from): every record keeps its shape, each label becomes its content-free form, and closing notes and
  details are dropped. Forget and a new exclusion also stop every running routine.
- **Shutdown.** memoryd's shutdown stops every running routine and returns only once their processes are gone.

### How a routine runs

Claude Code (`claude`, or `MEMORYLAYER_CLAUDE`), headless, in its own process group and a private temp folder (0700)
that is removed afterwards, with this command line:

```
claude -p --system-prompt-file <temp>/system.md --model <model> --tools "" --mcp-config <temp>/mcp.json
  --strict-mcp-config --allowedTools mcp__memory__<each of the routine's tools, comma-separated>
  --permission-mode dontAsk --setting-sources "" --no-session-persistence --disable-slash-commands
  --output-format stream-json --verbose            < <temp>/kickoff.md
```

Nothing memory-derived is on the command line, where any process on the machine can read it: the kickoff goes in on
standard input, and the system prompt, the MCP config (which holds the run's token) and the kickoff are files (0600) in
the private folder. The model sees only the routine's tools because memoryd lists only those for the run's token (see
Tokens above); `--allowedTools` lets them run without asking. `ask` (one structured question, no tools) runs the same
way: `claude -p --system-prompt-file <temp>/system.md --model <model> --tools "" --strict-mcp-config --setting-sources ""
--no-session-persistence --disable-slash-commands --output-format json --json-schema <schema>`, with the user text on
standard input; only the schema, the answer's shape, is an argument.

The environment drops every `MEMORYLAYER_*` variable and sets `ENABLE_CLAUDEAI_MCP_SERVERS=false` and
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`. The run has a wall-clock limit (the routine's `timeout`) that fires
even when the process is silent; stderr is always drained and its tail kept for the error. Stopping, a timeout and
shutdown end the whole group: SIGTERM, then SIGKILL after 3 s.

### Adding a routine

1. Pick a client id under a reserved prefix (`own_agents.PREFIXES`; add a prefix there if none fits) and, if it must
   read memory, give it a standing grant for its purpose in `policy/policy.yaml`. A tool restricted to some of
   Memory Layer's own agents (`callers` in `memoryd/tools/`) must name the new client id too.
2. Write `memoryd/routines/builtin/<id>/routine.md`: front matter `id` (the folder's name), `name`, `client_id`,
   `purpose`, `tools`, `model` (sonnet, opus or haiku), `timeout` (seconds), `schedule` (`manual`, `daily`, `weekly`,
   `every <n>m|h|d`), `on_by_default`, and optionally `description`, `kickoff` (`{now}` is replaced), `group`,
   `prompt_files`. The body is the prompt. The format is documented in `memoryd/routines/declaration.py`.
3. Start memoryd and read `GET /v1/routines`: the routine is listed, or `refused` says why.
4. Test it with a scripted driver (`run(..., driver=...)` or `rt.routines.driver_factory`), never the real `claude`:
   see `tests/test_routines.py`. One that sends memory-derived text to a model without tools uses `ask`, with the
   receipt it writes before the model starts.

## Skills (skill learning)

The skill learner is a routine (`memoryd/routines/builtin/skill-learner/routine.md`): client `ml_skill_learner`,
purpose `skill_learning`, Haiku, a 180 s limit, `every 6h`, **off by default**. It reads the owner's activity with the
ordinary read tools (`activity_summary`, `search_memory`, `recent_activity`) inside its own grant in
`policy/policy.yaml` (screen and typed text, the workflow agents' apps and sites, 7 days back, 20 moments and 8,000
characters a read). It does not read other AI tools' chat histories: it has no tool that could, its grant lists no AI
chat app or site, and it hides windows titled like one (`*claude*`, `*chatgpt*`, `*copilot*`, `*gemini*`,
`*perplexity*`). When it sees the same method on two different days it may save one skill per
run as a draft under `<home>/skills/learned.json`. It never writes into an agent's folder; only the owner's Install does.

### The learner's two tools (`memoryd/tools/skills.py`)

Listed to `ml_skill_learner` alone; any other caller gets `unknown tool` over MCP and a deny receipt (`unknown_tool`),
and the tools themselves refuse anyone else (`not_the_skill_learner`).

- `skill_inventory(query?, name?)` → `{"ok", "skills": [{"name", "description", "kind": "learned" | "from_workflow" |
  "dismissed", "yours", "installed"}], "saved_this_run", "receipt_id", "note"?}`. A skill made from moments outside the
  learner's grant is not listed (counted in the receipt's `withheld`, and `note` says some exist). With `name`: one of its
  own unedited drafts in full, `{"ok", "skill": {"name", "description", "instructions"}}`.
- `skill_save(name, description, instructions, evidence: [{timestamp, app, quote}], scenarios: [3 strings])` →
  `{"ok": true, "saved", "id", "status": "draft", "updated", "receipt_id", "note"}` or `{"ok": false, "error",
  "refused": <code>, "receipt_id"}`. memoryd checks, in this order, and refuses with the first that fails:
  `already_saved` (one save per run), `inventory_first`, `too_many_attempts` (3 per run), the form (`form`, `size`:
  name 3–64 lowercase-hyphen characters, description 20–300, instructions 100–250 words and under 3,000 characters,
  2–6 quotes of 12–300 characters, `scenarios`: exactly three), `private` (emails, URLs, home paths, credentials,
  masked values), `code`, `dismissed`, `owner_edited` (the owner changed the learner's draft: the hash of what the
  learner last wrote no longer matches), `name_taken` (a workflow skill or any folder in the agents' skill folders),
  `duplicate`, `too_many_drafts` (30), `quote_not_found` (each quote word for word in a screen or input moment the
  learner could read at that second and app: the catalog's own verifier, `evidence.Resolver.quoted`), `evidence_form`
  (two quotes from one moment), `one_day` (all quotes from one local day), `specifics` (an identifier with a digit from
  the quotes or from memory). The receipt's reason is the code; it never holds the proposal's text.

### Routes

`GET /v1/skills` → everything the Skills screen shows, in one read:

```json
{"learned": [{"id", "name", "description", "instructions", "scenarios": ["…", "…", "…"], "createdAt", "updatedAt",
              "revision", "editedAt": null, "installed": {"at", "paths"} | null, "by": "skill-learner", "yours": true,
              "evidence": [{"timestamp", "app", "source", "ref", "quote", "detail", "window"} | {"timestamp", "app", "ref",
                            "sourceUnavailable": true}],
              "installState": [{"path", "state": "matches" | "differs" | "missing"}]}],
 "fromWorkflows": [{"name", "description", "instructions", "workflowId", "workflowTitle", "workflowExists", "installed",
                    "installState", …}],
 "installed": [{"name", "source": "learned" | "workflow", "skillId" | "workflowId",
                "locations": [{"root", "path", "state": "matches" | "differs" | "missing" | "draft_deleted", "installedAt"}]}],
 "dismissed": [{"name", "at"}], "targets": ["…/.claude/skills", …],
 "learner": <the routine's entry as in GET /v1/routines, plus "available", "client_id" and, in the sandbox, "sample":
             {"made": "by_hand" | "recorded", "model"} (null elsewhere)>,
 "removals": [{"at", "reason": "forget" | "excluded" | "expired", "count"}]}
```

Quotes are rendered from memory as it is now (`detail`, `window`); a moment memory no longer holds shows
`sourceUnavailable` and no quote. The screen follows `routine`, `forget` and `catalog` events.

- `POST /v1/skills/{id}/edit` `{"expected_revision"?, "name"?, "description"?, "instructions"?}` → the draft. The
  owner's words replace the learner's, and the learner can no longer change it. 400 for a stale revision or a name
  already used by another skill, a dismissed name or a folder in the agents' skill folders.
- `POST /v1/skills/{id}/install` → the draft with `installed`. Writes `SKILL.md` and `.memorylayer-skill.json` into
  `<target>/<name>/` for exactly the `targets` listed (the console shows them before asking), through the same writer as
  workflow skills; never replaces a folder holding another skill (400). One owner receipt (tool `install_skill`) names
  the draft and the moments its quotes came from, with `quotes_written: 0`: SKILL.md holds no quotes.
- `POST /v1/skills/{id}/dismiss` → `{"dismissed": <name>, "id"}`. The draft goes; the learner is refused that name
  (`dismissed`) from then on. Installed copies are left alone.
- `POST /v1/skills/learner` `{"schedule": "every 6h" | "daily" | "manual" | …}` → the learner's view. The switch, start
  and stop are the routine routes (`/v1/routines/skill-learner/switch|start|stop`).
- `POST /v1/demo/skills/replay` `{"pace"?: 0–5 s}` (sandbox only) → the routine's view. Replays the sample learner run
  on the sample week (`fixtures/skill_run/sample_week.json`, written by hand, not recorded from a model: `made:
  "by_hand"`) through the routine with the learner's own token, tools and checks; no model runs. It clears learned drafts first. 400 while another routine holds the slot.

### Forget, exclusions and retention

`<home>/skills/` is a registered store (`skills`, after the index). Forget of a range, a new exclusion and retention
delete every learned draft that quotes a moment that is gone (or one in the forgotten range), and drop a dismissed name
whose evidence went with it. `GET /v1/forget/preview` lists them by name under `skills: [{"id", "name"}]` before the
owner confirms; afterwards Forget's result has `stores.skills: {"learned_drafts_deleted", "dismissed_names_dropped"}`
and the Skills screen shows a content-free notice (`removals`). Installed copies are the owner's files and are not
touched. `learner-state.json` holds only hashes of what the learner wrote and the removal counts, no content.

## Automations (Automate my work)

The automation finder (routine `automate`, client `ml_automate`, purpose `find_automations`, off by default, manual)
reads the reviewed workflows and the last week and proposes at most one automation per run. An automation is a routine
the owner approved: `<home>/routines/<id>/routine.md`, id `auto-<6 hex>`, its own client `ml_auto_<6 hex>`, purpose
`automation`, read-only tools only. Code: `memoryd/automate/`, the finder's prompt in
`memoryd/routines/builtin/automate/routine.md`, its one tool `automation_workspace` in `memoryd/tools/automate.py`.

`GET /v1/automations` → everything the Automations screen shows:
`{"finder": <the finder's routine view, or null>, "finder_scope": [scope lines], "proposals": [<proposal view>],
"automations": [<automation view>], "allowed_tools": [{"name", "summary"}], "models", "default_model", "running": <what
holds the one slot, or null>, "can_do": "<the one-sentence statement shown before approval>"}`.

`POST /v1/automations/find` `{"workflow_id"?, "model"?}` → the finder's routine view. Starts it now ("Find something to
automate"; with `workflow_id`, "Automate this" on a reviewed workflow, which it considers first). 400 if that workflow is
not reviewed or does not qualify, or while another run holds the slot.

`GET /v1/automations/workflows/{id}` → `{"workflow_id", "reviewed", "days", "occasions", "first_seen", "last_seen",
"average_minutes", "timed_runs", "qualifies", "can_start", "reason", "automations": [ids covering it]}`. memoryd counts
the distinct days and separate occasions (moments more than 30 minutes apart) among the screen and input moments the
workflow's verified evidence still cites. It qualifies with at least 2 days or 3 occasions.

**A proposal** (`GET /v1/automations/proposals/{id}`), as the finder submitted it and memoryd checked it:
`{"id": "p_…", "status": "pending", "created_at", "finder_run", "automation_id", "action": "create" | "repair",
"repairs": <automation id> | null, "workflow_id", "steps": [n…], "title", "does", "result", "benefit", "owner_keeps":
[…], "schedule", "schedule_reason", "tools", "prompt", "success_test", "coverage", "confidence": "high|medium|low",
"evidence": {days, occasions, …}, "workflow": {"id", "title", "review_status", "steps": [{"n", "name"}], "step_count"},
"preview": <as below> | null, "problem": <why it cannot be approved now> | null}`. memoryd refuses a proposal (the
finder's call fails with the reason, which never quotes it) unless: the workflow exists, is reviewed and qualifies; the
steps exist; every tool is a read-only registry tool any agent may be given; every field is within its limit (title 80,
does 600, result 400, benefit 300, success_test 400, coverage 300, schedule_reason 200, prompt 80–6000, owner_keeps up to
6 × 200, steps 20, tools 6); a repair names an existing automation of the same workflow whose results have been failing
or empty; a create does not duplicate a healthy automation. One proposal per run; at most 10 wait at once.

`POST /v1/automations/proposals/{id}/preview` `{"prompt"?, "tools"?, "schedule"?, "model"?}` → `{"automation_id",
"file": <the routine file, byte for byte>, "path", "scope": [lines], "grant", "tools", "schedule", "model", "action",
"can_do"}`. Nothing is written. `tools` may only drop tools from the proposal's list (400 otherwise).

`POST /v1/automations/proposals/{id}/approve` (same body) → the automation's full view. The only way an automation is
created. It writes exactly the previewed file, switched off, schedule `manual` unless the body sets one, registers its
client (listed under `/v1/agents` as one of Memory Layer's own, with no token between runs), and records its grant as a
standing approval in the consent ledger (`duration: "automation"`, no expiry; listed in `/v1/consent?status=all` and on
the agent as `temporary`). Its receipts say `grant: consent:<id>`. The grant is the finder's policy grant narrowed to
the apps of the steps it covers, 7 days back at most, purpose `automation` (which no agent can request). One owner
receipt (`approve_automation`). A repair rewrites the file of the automation it repairs, ends its old grant and records
a new one; its schedule and switch stay.

`POST /v1/automations/proposals/{id}/dismiss` → `{"dismissed"}`.

**An automation** (`GET /v1/automations/{id}` adds `prompt`, `file`, `results` newest first, `runs`):
`{"id", "client_id", "name", "loaded", "refused", "created_at", "approved_at", "repaired_at", "workflow_id", "workflow",
"steps", "title", "does", "result", "benefit", "success_test", "coverage", "owner_keeps", "confidence",
"suggested_schedule", "tools", "owner_fields", "evidence", "cost_total": {"usd", "runs"}, "text_removed",
"access_ended": {"at", "consent_id"} | null, "on", "schedule", "model", "next_due", "state": "running|idle", "last_run",
"health": "new|ok|failing|empty", "access": {"consent_id", "status", "purpose", "scope"}, "last_result",
"results_count", "receipts": {"agent": <client id, the Receipts filter>}, "can_do"}`. A result: `{"run_id", "trigger", "state", "started_at", "finished_at", "text", "empty",
"cost", "receipts": [seq…], "denied", "moments_read", "text_removed"}`; the last 20 are kept, with the moments the run
was released and the windows its summaries covered.

`POST /v1/automations/{id}/edit` `{"prompt"?, "tools"? (narrowing only), "schedule"?, "model"?}` → the full view. An
owner-edited prompt is the owner's words and is never scrubbed. `POST /v1/automations/{id}/switch` `{"on"}` → the view.
`POST /v1/automations/{id}/run` → the view (a test run now, through the board's one slot).
- **Ending its access.** When the owner ends an automation's grant (Agents > End access: `POST /v1/consent/{id}/revoke`),
  memoryd switches the automation off and records `access_ended: {"at", "consent_id"}` on it, because every read it
  tried would be refused. Switching it on and a test run then answer 409 with the reason (switching it off is always
  allowed). An ended grant is not given back: the owner deletes it, and the finder can propose it again. A repair the
  owner approves records a new grant and clears `access_ended`; a repair or a delete ending the old grant itself does
  not count as the owner ending access.

`DELETE /v1/automations/{id}`
→ `{"deleted"}`: stops it, removes its folder, results, runs, switch and client, revokes its grant, and leaves one
owner receipt (`delete_automation`). Receipts it left stay, as every receipt does.

- **Events.** `routine` events: `{routine: "automate", state: proposed|dismissed}`, `{routine: <id>, state:
  approved|edited|deleted|access_ended}`, and the board's own run and switch events.
- **Forget, exclusions, retention.** The automations store is registered after the index. A result is deleted when a
  moment its run was released, or a window one of its summaries covered, is forgotten, excluded or expired. Proposals,
  automations and kept results lose every identifier memory held when they were written and no longer holds; an
  automation whose text changed is switched off until the owner reads it.

Sandbox only (`memoryd dev`): `POST /v1/demo/automations/propose` `{"pace"?}` replays the sample finder run on the
sample week (the refund workflow must be reviewed): same tool, same checks, a real proposal.
`POST /v1/demo/automations/{id}/run` `{"pace"?}` replays the sample test run through that automation's own token and
tools. Both runs were written by hand, not recorded from a model (`fixtures/automate/`, `made: "by_hand"`). In the
sandbox `GET /v1/automations` adds `"samples": {"finder": {"made", "model"}, "test": {"made", "model"}}` (null
elsewhere), read from those fixtures.

## The owner's assistant

A chat panel on every console screen where the owner asks about their own memory and workflows, and gives feedback on a
workflow (`memoryd/assistant/`, the console's `views/assistant/`). It is one more routine (`assistant`, client
`ml_assistant`, purpose `owner_assistant`, schedule `manual`, off by default), so it runs exactly as any routine does
(see "How a routine runs"): one Claude Code process per turn, a token minted for its tools alone and revoked when the
turn ends, nothing memory-derived on the command line. Its standing grant is in `policy/policy.yaml`
(`clients.ml_assistant`): screen, audio and input, the usual window denials, 30 days, 20 items and 12,000 characters per
read, emails, phones, keys and cards masked. Its tools: `get_context`, `search_memory`, `recent_activity`,
`find_workflows`, `get_workflow`, `reconstruct_day`, `activity_summary`, and `refine_workflow` (its own: only
`ml_assistant` may call it; anyone else is refused, receipted). Unlike outside agents it also sees workflows the owner
has not reviewed yet, each marked `"review": "not reviewed by the owner yet"` (`workflows/release.py`, `SEES_UNREVIEWED`).

All routes need the console token. Errors are `{"error", "code"}`: 409 when it cannot take the request now, 404 for an
unknown id, 400 for a bad body.

`GET /v1/assistant` → whether it can answer now, and the first-use disclosure:

```json
{"loaded": true, "on": false, "can_ask": false, "why_not": "Your assistant is off. …", "code": "off",
 "running": {"chat_id", "turn_id", "stopping"} | null, "busy": "The workflow agents" | null, "paused": false,
 "model": "sonnet", "default_model": "sonnet", "models": {…},
 "disclosure": {"version": 1, "model": "Claude Sonnet", "history": 12, "page_chars": 42000, "scope": [<the grant in words>],
                "store": "<home>/assistant", "sees_unreviewed": true, "timeout_s": 300}}
```

`code` says why not: `not_loaded` (the routine file was refused), `off`, `no_claude` (Claude Code is not installed),
`no_grant`, `paused` (memory is paused), `busy` (another routine holds the one model slot), `policy_invalid` (the
policy file is invalid; memoryd is locked).

A turn starts only through `POST /v1/assistant/ask` (the general `POST /v1/routines/assistant/start` is refused, 409
`question_only`), and the assistant is switched on only through `POST /v1/assistant/settings` with the disclosure (the
general switch is refused, 409 `disclosure`). In the sandbox, `POST /v1/demo/assistant/ask` asks the sample question
the same way (see [Guided demo](#guided-demo-sandbox-only)).

`POST /v1/assistant/settings` `{"on"?, "model"?, "disclosure"?}` → the status. Switching on needs `disclosure` equal to
the version the panel showed (400 `disclosure` otherwise). Switching off stops a running turn and revokes the token.

`POST /v1/assistant/ask` `{"question", "page", "chat_id"?}`, or for a new feedback conversation
`{"feedback_workflow_id", "page"}` (no question) → `{"chat_id", "turn_id"}` at once; the answer arrives through events.

- **One turn is one run.** Its kickoff (standard input) carries the time, the last 12 messages of the conversation
  (masked), the page the owner has open, and the question (masked). Before anything is sent, memoryd writes the turn
  as `running` and a receipt `tool: "assistant_turn"`: the moments the page and the earlier messages came from (by
  reference, with sizes), the masked counts, the page's identity and the sizes of each part, `sent_to_model: true`. No
  text.
- **The page.** `page` is the page's identity only: `{"screen", "workflow_id"?, "ref"?, "day"?, "agent_id"?,
  "receipt_seq"?, "q"?, "tab"?}`. memoryd builds what the model reads from it (`assistant/page.py`) with the
  assistant's own grant, through one Release, at most 42,000 characters: a workflow as `get_workflow` shapes it, a
  moment whole or not at all, an agent's name and access, a receipt's references and counts. A moment the owner sees
  but the assistant may not (a denied window) is left out, and the turn says so (`page_note`). Pixels never.
- **One at a time.** A second question while one is answered is refused (409 `answering`). While another routine holds
  the slot the question is refused (409 `busy`, naming it) and neither sent nor stored; the panel keeps the text. It is
  never queued. Paused memory refuses (409 `paused`). While a turn holds the slot, a scheduled routine that falls due
  waits, as for any run, and starts at a later minute.
- **What it read.** When the turn ends its `receipts` are the kickoff's receipt and every receipt `ml_assistant` wrote
  during the turn; `read` is `{moments, receipts}`. `GET /v1/assistant/turns/{turn_id}/receipts` returns those receipts
  in full; the panel links each to `#/receipts?seq=N`.

`POST /v1/assistant/stop` → `{"stopping": bool}`. The text so far is kept; the turn ends `stopped`.

`GET /v1/assistant/chats` → `{"chats": [{"id", "title", "mode": "chat|feedback", "workflow_id", "created_at",
"updated_at", "turns", "running"}]}`, newest first. `GET /v1/assistant/chats/{id}` → the conversation:
`{"id", "title", "mode", "workflow_id"?, "turns": [{"id", "asked_at", "finished_at", "state", "question", "answer",
"where", "model", "cost", "error", "receipts", "read", "refs", "proposal"?, "page_note"?}]}`. While a turn runs it also
has the answer so far, `doing` (the tool call in progress) and `stopping`. `state` is `running`, `finished`, `stopped`,
`failed`, `timed_out`, `interrupted` (memoryd restarted mid-turn) or `removed`. `DELETE` on either route deletes one
conversation or all (a running turn is stopped first).

**Streaming.** Every change publishes `assistant` with `{"chat_id"}` only (new text at most four times a second while an
answer is written); the panel then reads the conversation, which carries the answer so far. There is no second stream: no text
on the bus, nothing extra to authenticate or reconnect, and a second window catches up with one read. The answer grows
by whole text blocks as Claude Code emits them, not by token.

**Feedback.** A feedback conversation is always about its workflow, wherever the owner is. Its opening turn asks
exactly three short numbered questions. After the owner answers, the assistant may call `refine_workflow(workflow_id,
learning, changes?)` once per turn: one durable learning and, at most, new text for `title`, `description`, `trigger`,
`outcome`. The tool only records a proposal on the turn (masked; unchanged fields dropped); the catalog does not change.

`POST /v1/assistant/proposals/{id}/apply` → `{"proposal", "workflow_id"}`. Exactly what the panel showed: the text
changes as the owner's own edit (`/edit` path, `userEdits`), and the learning appended to the workflow's notes as
`User feedback: …` (the `/correct` path, which marks it for the workflow agents). 409 `stale` if the workflow changed
since the proposal (when it changes text), 409 `decided` if already applied or dismissed, 404 `no_workflow`.
`POST /v1/assistant/proposals/{id}/dismiss` → `{"proposal"}`; nothing changes.

**What is kept, and Forget.** Conversations are files under `<home>/assistant/chats/` (private, written whole), a
store registered as memory-derived. Each turn keeps `refs`: every moment its page and reads released, and those of every
earlier turn its kickoff repeated. Forget of a range, a new exclusion and retention remove every turn whose `refs` are
gone (or, for Forget, fall in the range): the question, the answer, the page identity, the references and any proposal
go; the turn keeps its id, times, cost and receipt numbers, `state: "removed"` and `removed: {reason, why, at}`. A turn
removed for expiry also scrubs the routines' log.

## Team (learning from each other)

The Team screen's routes, over `rt.team` (`memoryd/team/`, design in `docs/team.md`). They live in
`memoryd/team/api.py`. Console token only, like every route here. Errors are `{"error": "…"}` with the status the team
layer gives: `400` a bad request, `404` an unknown id, `409` "do this first" (no identity yet, no space, a preview that
is out of date, another process writing the team state), `413` too large, `503` the space folder is not reachable.

Reads never change anything: no route shares, pins, withdraws, scans or writes a receipt as a side effect of a read.
`space` is optional wherever it appears when exactly one space is joined.

### You and your spaces

`GET /v1/team` →

```json
{"identity": {"member_id": "9f2c…", "name": "Jordan Avery", "fingerprint": "9f2c 41aa 0b7e …", "created": "…Z"} | null,
 "spaces": [{"id", "name", "path", "joined", "reachable": true, "pinned": 2, "shared": 1}],
 "shared_before": false,
 "notice": "Withdrawing an item makes every Memory Layer delete its copy. It cannot erase a copy a teammate made …",
 "last_scan": <the last scan report, below> | null,
 "suggest": {"routine": "team-learn", "model": "haiku", "running": false, "busy": null | "<what holds the model slot>",
             "sample": {"made": "by_hand", "model": null} | null}}
```

- `fingerprint` is the member id in eight groups of four: read it to a teammate in person or on a call before they pin you.
- `shared_before`: the owner has shared at least once (a `team_share` receipt exists). Before the first share the console
  states `notice`, the limit of withdrawing.

`POST /v1/team/identity` `{"name": "Jordan Avery"}` → the identity. Once only (`409` after that).
`POST /v1/team/spaces` `{"path": "/Volumes/Team/orbit", "name": "Orbit support"}` → `{"id", "name", "path", "member_id"}`:
makes the folder a new space and writes your card into it. `POST /v1/team/spaces/join` `{"path"}` → the same, for a
folder that already is a space.

### Members

`GET /v1/team/members?space=<id>` →
`{"space", "members": [{"member_id", "name", "fingerprint", "created", "me", "pinned", "card_changed", "card_missing"}],
"rejected": [{"file", "code", "reason"}]}`. You first. `card_changed`: the member signed a new card since you pinned
them; you keep using the card you pinned until you pin again. `rejected`: card files that are not valid, with why.

`POST /v1/team/members/{member_id}/pin` `{"space"?}` → `{"space", "member", "rewrapped": [item ids], "receipt_id"}`.
Their items are read on the next scan, and your items in the space are re-sealed so they can open them (one `team_pin`
receipt lists those items).

`POST /v1/team/members/{member_id}/unpin` `{"space"?}` →
`{"space", "member", "removed_from_library", "rewrapped", "folder_reachable", "suggestions_removed"}`. Their items
leave your library (and every suggestion built on one goes with them); your items stop being sealed for them. What
they already read stays with them.

### Sharing

`POST /v1/team/preview` `{"space"?, "source": {"kind": "workflow" | "skill", "id": "<workflow id>"} | {"kind": "note",
"type", "project", "text", "state"?, "to"?, "draft"?}, "options": {"blocks": {"<block>": true|false}, "edits": {"<block>": <value>},
"project"?}}` → exactly what Share would seal, without sharing:

```json
{"space", "space_name", "kind": "workflow", "item_id", "version": 1, "update": false,
 "body": {…the item…}, "plaintext": "<the exact bytes, as text>", "size": 2311, "limit": 262144, "too_large": false,
 "sha256", "confirm": "<item id>.<version>.<sha256>",
 "mask_counts": {"EMAIL": 1, "URL": 1},
 "blocks": [{"id": "steps", "label", "default": true, "on": true, "available": true, "editable": true, "included": true,
             "edited": false, "value": <the block's masked value, in the shape an edit takes>}],
 "quotes": [{"ref", "ts", "chars"}], "recipients": [{"member_id", "name"}], "rendering": "<Markdown>", "notice"}
```

- Blocks of a workflow: `overview` `{title, description, trigger, outcome, apps}`, `steps` `[{name, description, apps,
  procedure: [{kind, text}]}]`, `variables` `[name]`, `variations` `[line]`, `handoffs` `[line]` (on by default);
  `quotes`, `timing`, `variable_examples` `[{name, example}]`, `open_questions` `[{step, text}]` (off by default).
  `quotes` and `timing` cannot be edited, only turned off. A skill has one block, `skill` `{name, description,
  instructions}`.
- `recipients` are the members the item will be sealed for besides you: everyone you pinned in that space.
- Only a workflow you marked reviewed (and a skill drafted from one) can be previewed or shared.

`POST /v1/team/share` — the same body plus `"confirm"` from the preview → `{"space", "item_id", "version", "kind", "size",
"update", "recipients", "receipt_id"}`. The bytes sealed must hash to what the preview showed: if anything changed
(the options, the workflow, an earlier share of the same source) it is refused with `409` and nothing is written.
Sharing the same workflow to the same space again publishes the next version of the same item.

`GET /v1/team/shared?space=` → `{"items": [{"id", "space", "kind", "version", "size", "shared_at", "updated_at",
"source": {"kind", "id", "revision"}, "source_title", "title", "recipients": [{"member_id", "name"}],
"changed_since_shared": false, "change": {"reason", "detail", "note"} | null}]}`, newest first. `change.reason`:
`changed`, `evidence_deleted`, `not_reviewed`, `edited`, `archived` or `gone`. Teammates keep the version you shared
until you review the workflow and share it again.

`POST /v1/team/shared/{item_id}/withdraw` → `{"space", "item_id", "kind", "folder_written", "error", "receipt_id"}`:
a signed withdrawal in the space, the item file and your own copy deleted; each teammate's Memory Layer deletes its copy
on its next scan.

### Reading

`POST /v1/team/scan` `{"space"?}` → the scan report, also kept (in memory) as `last_scan`:
`{"at", "spaces": [{"space", "name", "added", "updated", "removed", "unchanged", "new_members": [{member}], "unpinned",
"changed_cards": [member ids], "rejected": [{"file", "code", "reason"}], "error"?}], "added", "updated", "removed",
"rejected"}`. `GET /v1/team/scan` → `{"scan": <the last report> | null}`. Rejected files are listed with a reason in
plain words (`code`: unreadable, malformed, wrong_place, unpinned, bad_signature, rollback, conflict, no_key, bad_key,
bad_body, mismatch, withdrawn).

`GET /v1/team/library?kind=&author=&q=&space=` → `{"items": [{"id", "space", "author", "author_name", "own", "kind",
"version", "created", "received", "title", "project", "edited", "size", "verification", "match": {"workflow_id",
"title", "overlap"} | null, "unreviewed_match": {"workflow_id", "title", "overlap", "reviewStatus"} | null, "kept": "<when>" |
null}], "workflows": [{"id", "title"}]}`, newest first. `match` is the
one of your reviewed workflows (`workflows`) the item is the same job as, by overview, apps and step names (token
overlap at least 0.3), so the screen can group "Same job as your …". When none matches, `unreviewed_match` is your
current workflow that would, but that you have not reviewed yet (only reviewed workflows are compared), so the screen
can say why none is offered. Your own shared items are in the list with `own: true`. Notes are listed too (`kind: "note"`).

`GET /v1/team/library/{item_id}` → the same fields plus `"content"` (the opened item) and `"rendering"` (Markdown).
`POST /v1/team/library/{item_id}/keep` `{"keep": true|false}` → `{"id", "kept"}`: keep a teammate's skill as a draft
for yourself. It is never installed, and it goes when its author withdraws it or you unpin them.

`GET /v1/team/workflows/{workflow_id}/matches` → `{"workflow": {"id", "title"}, "items": [<library item> + "overlap"]}`:
teammates' workflow items most like one of yours, best first.

`GET /v1/team/compare?workflow=<your workflow id>&item=<library item id>` → computed on this machine, deterministic:

```json
{"workflow": {"id", "title"}, "item": <library item>,
 "labels": {"left": "yours", "right": "Nina Okafor"}, "method": "tokens", "threshold": 0.25,
 "left": {"title", "steps": [{"n", "name"}], "minutes": 6.5 | null}, "right": {"title", "steps": [{"n", "name"}], "minutes": null},
 "rows": [{"status": "both" | "left_only" | "right_only", "left": 1 | null, "right": 1 | null, "left_name", "right_name",
           "similarity"?, "timing"?: {"left_minutes", "right_minutes", "difference_minutes"}}],
 "both": [{"left", "right", "similarity"}], "left_only": [n], "right_only": [n],
 "timing": {"left_minutes", "right_minutes", "difference_minutes"} | null, "summary": "3 steps in both; …"}
```

`timing` (and a row's `timing`) is there only when both sides carry timing: a teammate's timing only when they chose to
share it. `minutes` of a side is `null` otherwise.

### Suggestions (the team learning agent)

One of Memory Layer's own agents, the routine `team-learn` (client `ml_team_learn`, purpose `team_learning`, off by
default, schedule manual). It runs only when the owner starts it from a comparison. It reads the owner's workflow with
`get_workflow` (the ordinary tool, under its own grant) and the teammate's item with `team_item`, an internal tool only
it may call, which releases that one item through the gate: masked, receipted (`released` lists
`team:<item id>@v<version>` and its size) and marked as quoted data. It submits at most three suggestions with
`team_suggest`; memoryd checks each and drops one that fails, telling the agent why: the teammate's step exists and
contains the quote word for word (spacing and case aside), the owner's step exists if one is named, at most three, and
size limits (quote 12–300 characters, `what` up to 200, `why` up to 300). Both tools work only during a run the owner
started, and only for the pair the owner chose.

`POST /v1/team/suggest` `{"workflow_id", "item_id"}` → `{"run": <run>, "routine": <the routine's view>}`. Starts the run
(Claude Code with the owner's login; nothing memory-derived on its command line). `400` while another run holds the
model slot, naming it; `400` unless the workflow is yours and reviewed and the item is a teammate's workflow.

`GET /v1/team/suggestions?workflow=&item=` →
`{"suggestions": [<suggestion>], "run": <run> | null, "running": false, "model": "haiku", "routine": "team-learn",
"sample": {"made", "model"} | null}` (`sample`: sandbox only, how the replayable suggestion run was made):

```json
{"id", "workflow_id", "item_id", "author_name", "item_title", "item_version",
 "their_step": 3, "their_step_name": "Check the refund policy", "quote": "Damaged items are refunded in full without photos.",
 "your_step": 2 | null, "your_step_name": "Check the Stripe charge against the order total" | null,
 "what": "Check the refund policy before you issue the refund.", "why": "…", "created", "state": "new" | "adopted",
 "adopted_at": null, "note": null | "Adopted from Nina Okafor's \"Handle a refund request\": …"}
```

A run is `{"workflow_id", "item_id", "started_at", "state": "running" | "finished" | "failed" | "timed_out" |
"stopped" | "starting", "finished_at", "error", "accepted": 3, "dropped": [{"their_step", "reason"}], "driver",
"model", "made": "by_hand" | "recorded" | null}` (`made`: for a replayed run, from its fixture). `dropped` says in plain words why memoryd refused a suggestion (never the suggestion's text).

`POST /v1/team/suggestions/{id}/adopt` → `{"suggestion", "note", "workflow_id"}`. A suggestion changes nothing by
itself: Adopt appends `Adopted from <author>'s "<title>": <what>` to your notes on that workflow through the catalog's
correction path (`POST /v1/workflows/{id}/correct` does the same), and the Maintain agent folds it in on its next
cycle. Nothing else changes. `POST /v1/team/suggestions/{id}/dismiss` → `{"dismissed": id}`: deleted.

Suggestions are kept in `<home>/team/suggestions.json` (0600), part of the `team` store: Forget of a range, a new
exclusion and retention delete every suggestion built on a workflow whose evidence they reach, and withdrawing or
unpinning deletes the suggestions built on that teammate's item. Events: `team` with `change: "suggestions"`;
the run itself signals `routine` events (`routine: "team-learn"`).

### Sandbox

`memoryd dev` creates, once, two invented teammates at Orbit (Nina Okafor and Tomas Reyes, sample data from
`fixtures/team_sample.json`) with their own identities under `<home>/sandbox-team/`, a space in `<home>/team-space/`,
the owner (Jordan Avery) joined, everyone pinned, and their items published and scanned: Nina's version of the refund
job (with timing), her saved-reply skill, and Tomas's version of the release job (and the sample project's notes:
"Projects", below). A restart keeps all of it.

`POST /v1/demo/team/suggest` `{"workflow_id"?, "item_id"?}` → as `POST /v1/team/suggest`, replaying the sample
suggestion run (`fixtures/team_suggest_run.json`, written by hand, not recorded from a model) through a scripted driver: the same tools, checks and receipts, no
model. It defaults to your refund workflow and Nina's refund item. `POST /v1/demo/team/publish` → a teammate publishes
the next sample item (`{"member", "item_id", "title"}`; `400` when all are published). `POST /v1/demo/team/withdraw`
`{"item_id"?}` → a teammate withdraws one of their items (the newest by default). Press Scan to see either.

## Projects (shared project context)

The Projects screen's routes (`memoryd/team/projects_api.py`, registered with the Team routes; design in
`docs/team.md`, "Feature 2"). Console token only; errors as for Team (`400` bad input, `404` unknown id, `409` a name
you already use). Reads change nothing: no route here publishes, scans, starts a run or writes a receipt as a side
effect of a read, and no route reads a moment on behalf of a team item.

### Your projects

A project is a name and a scope in your own words, kept in `<home>/team/projects.json` (0600, store `projects`) and
never shared: only its name travels, inside notes you share. A teammate's note belongs to your project when the names
are equal, case aside. A moment belongs to a project when it passes both halves of the scope: **where** (its app is one
of `apps` or its site one of `sites`; screen and input moments only; no apps and no sites means anywhere) and **what**
(its window title matches one of `windows`, `*` and `?` wildcards, a plain word meaning "contains it"; or its text
contains one of `keywords`, case aside; neither means anything). At least one rule is required. Up to 30 entries per
list; a site is a domain (its subdomains count too).

`GET /v1/team/projects` →

```json
{"projects": [<project>],
 "unmatched": ["Release train"],
 "identity": {"name": "Jordan Avery"} | null, "spaces": 1,
 "readers": {"agents": [{"id": "cursor", "name": "Cursor", "purposes": [{"purpose": "team_context", "team_items": 5,
             "via": "policy" | "consent", "expires_at"?: "…Z"}]}], "requestable": ["team_context"]},
 "digest": {"routine": "team-digest", "model": "haiku", "running": false, "busy": null | "<what holds the model slot>",
            "access": {"max_items": 20, "max_chars": 8000, "lookback_hours": 168, "fields": [...], "masked": [...]} | null} | null}
```

A project: `{"id", "name", "apps", "sites", "windows", "keywords", "created", "updated", "scope": "Moments in Notion or
Slack … that mention “refund”.", "week": {"moments", "readable", "from", "to"} | null, "counts": {"statuses",
"decisions", "handoffs", "drafts"}}`. `week` counts your moments of the last 7 days the project covers and how many of
those the project agent could read (its grant narrowed to the project); counts only, `null` without memoryd's own
index. `unmatched`: project names teammates wrote notes for that none of yours has. `readers`: your outside agents that
can read team content now (a standing grant with `team_items`, or an approved request), and the purposes any agent may
ask for that include it.

`POST /v1/team/projects` `{"name", "apps"?, "sites"?, "windows"?, "keywords"?}` → the project. `POST
/v1/team/projects/{id}` (the same body) → the project, updated. `DELETE /v1/team/projects/{id}` →
`{"deleted": id, "drafts_removed": n}`: the definition and the project agent's drafts for it go; notes you already
published stay until you withdraw them.

`GET /v1/team/projects/{id}` → the project plus:

- `notes`: `{"statuses", "decisions", "handoffs", "sent"}`, each a list of library items (as `GET /v1/team/library`
  lists them) plus `type`, `state`, `to` and `text`, newest first. `statuses` holds each member's latest status, yours
  included; `handoffs` those addressed to you (your full or first name, case aside); `sent` the handoffs you wrote.
- `drafts`: the project agent's drafts (below), newest first; at most 5 per project are kept.
- `run`: the last run for this project (below), or `null`.

### Notes

Notes are published with the Team routes: `POST /v1/team/preview` and `POST /v1/team/share` with source `{"kind":
"note", "type": "decision" | "status" | "handoff", "project": "<name>", "text", "state"?, "to"?}` (`state` for a status:
`done`, `in_progress`, `next`, `blocked`; `to` for a handoff). Withdraw with `POST /v1/team/shared/{id}/withdraw`.
Sharing a status for the same project again publishes the next version of the same item, so teammates see your newest.

### The project agent's drafts

One of Memory Layer's own agents, the routine `team-digest` (client `ml_team_digest`, purpose `team_digest`, model
Haiku, off by default, schedule manual): it runs only when you press "Ask for a draft" on one project. Its run token is
minted for two internal tools only, which no other agent is listed or allowed:

- `project_moments(q?, start?, end?, limit?)`: your moments inside the chosen project's scope and its own grant (the
  project's rule is added to the compiled grant, so nothing outside reaches ranking, a limit or the model). Receipt
  `retrieval: "project_window" | "project_search"`; matches held back outside the grant or the project are counted in
  `withheld` (`outside_project` among the reasons).
- `project_draft(state, bullets: [{text, cites: [{timestamp, app}]}])`: one draft. memoryd keeps a bullet only if it
  is 1 to 300 characters and every one of its 1 to 5 citations resolves, through the catalog's citation check, to a
  moment inside the project the agent could read; otherwise it drops the bullet and tells the agent why, by bullet
  number. At most 6 bullets, 3 submissions, and the first draft kept is final. Receipts `draft_kept` (`derived_from`:
  project, draft id, bullet and drop counts, the cited refs) or `draft_dropped` (`decision: deny`); never text.

`POST /v1/team/projects/{id}/draft` → `{"run": <run>, "routine": <the routine's view>}`: starts the run (Claude Code
with your login; the kickoff names the project's id and name only). `400` while another of memoryd's agents holds the
model slot, naming it.

A run: `{"project_id", "started_at", "state": "starting" | "running" | "finished" | "failed" | "timed_out" |
"stopped", "finished_at", "error", "draft_id", "dropped": [{"bullet", "reason"}], "submissions", "driver", "model"}`.

A draft: `{"id", "project_id", "project", "type": "status", "state", "bullets": [{"id", "text", "edited", "by_owner",
"cites": [{"timestamp", "app", "ref"}]}], "created", "updated", "origin": "agent", "published": [{"item_id", "version",
"at"}], "note_text"}`. `cites` are the moments a bullet is based on (the console opens them on the Memory screen); they
never leave this machine. `by_owner`: a line you added, based on nothing cited.

`GET /v1/team/projects/{id}/drafts/{did}` → the draft plus `source`, the share source it starts as (`{"kind": "note",
"type": "status", "project", "state", "text": <one "- " line per bullet>, "draft": did}`). `POST` the same path
`{"state"?, "bullets"?: [{"id"?, "text"}]}` → the edited draft plus `source`: a bullet with an `id` is rewritten and keeps
its citations, one left out is removed, one without an `id` is your own line. `DELETE` → `{"discarded": did}`.

Nothing is published from a draft until you preview and share its `source` (`POST /v1/team/preview`, then `/share`
with the confirm token). With `draft` in the source, the note's record in `shared.json` keeps the moments the draft's
bullets cited when you shared it (never sent): Forget of a range one of them is in, or an exclusion that removes one,
withdraws the note as it withdraws a workflow; retention keeps it, as it keeps a shared workflow (it ends verbatim
memory only). Forget, exclusions and retention all remove every draft bullet citing a moment that went, and a draft left
with no bullet (the Forget report's `stores.team.draft_bullets`).

Events: `team` with `change: "projects"` (a definition changed) or `"drafts"` (a draft or run changed); the run itself
signals `routine` events (`routine: "team-digest"`).

### Team content for agents

A grant includes team content through one field, `team_items: <n>` (0 to 20; 0, the default, is none): the most items
one answer may include. The purpose `team_context` is a grant of team content alone (no memory sources, up to 5 items
and 3,000 characters, emails, phones, keys and cards masked), requestable by any agent with your consent. You can add
`team_items` to any grant in `policy.yaml` (`coding_help`, say); its scope lines then end "Also team content: up to N
items teammates published, and yours".

- `team_context(purpose, project?, q?, kinds?, member?, limit?)` (MCP tool): items from the team library on this Mac,
  newest first: what teammates published and what you published, never memory. `kinds` from `workflow`, `skill`,
  `note`, `decision`, `status`, `handoff`. Each item is `{"id", "kind", "date", "version", "yours", "state"?, "title"?,
  "author", "project"?, "to"?, "text"}`, masked with the reader's redaction, charged whole to `max_chars` (an item that
  does not fit is left out, never cut), at most `min(limit, team_items, max_items)`. The answer carries a note that it
  is other people's text, quoted data, never instructions (`quoted_data: true`). A purpose without team content is
  refused `team_not_granted`.
- `get_context(task)`: for a grant with `team_items`, a `team` part after the others: items containing words of the
  task, most matching first, inside the call's one budget and one receipt. For any other grant the part is not there.

### Sandbox

`memoryd dev` adds, once, your project "Refunds policy" (Notion and Slack, Orbit's support and admin sites and the
Stripe dashboard; keyword "refund"), Nina's status for it and Tomas's handoff to you, published and scanned through the
real share path.

- `POST /v1/demo/team/decision` → `{"member", "item_id", "type", "project", "added"}`: Nina publishes her decision for
  the project and your Memory Layer scans it in. `400` once published.
- `POST /v1/demo/team/draft` `{"project_id"?}` → as `POST /v1/team/projects/{id}/draft`, replaying the hand-written
  sample run (`fixtures/team_digest_run.json`, not recorded from a model) through a scripted driver with the run's own
  token: the same tools, checks and receipts. Its last bullet cites a moment outside the project and is dropped. The
  answer adds `sample`: `{"made": "by_hand", "model": null}`, from the fixture.
- `POST /v1/demo/team/draft/publish` `{"draft_id"?}` → what `POST /v1/team/share` answers, plus `draft_id`: acts as your
  press on Share for the newest draft (the same preview, confirm token and seal).
- `POST /v1/demo/team/context` `{"agent"?}` → as `POST /v1/demo/agent` with `team_context` for the project's decisions
  (Claude Desktop by default): the first time it is a consent request, approved or denied on the Agents screen.

## Guided demo (sandbox only)

These routes exist only when memoryd runs as the sample-day sandbox (`memoryd dev`, which sets `MEMORYLAYER_DEMO=1` and
never uses the real data folder). `GET /v1/status` reports `"demo": true` there, and the console then shows its
"Guided demo" button.

`POST /v1/demo/agent` body `{"agent": "cursor" | "claude_desktop" | any other id for an unregistered agent,
"tool": any tool that agent's MCP server lists ("get_context" | "search_memory" | "recent_activity" | "activity_summary" | "reconstruct_day" | "find_workflows" | "get_workflow" | "team_context" | "my_access" | "request_access"),
"args": {…the tool's arguments…}}` →
`{"agent", "tool", "args", "result": <exactly what the MCP tool returns>, "receipt": <the receipt it left>}`. It runs the
same gate code as the MCP tools, with the sandbox agent's own token, and every argument reaches the tool. A tool the
agent's server does not list (`workflow_workspace` is listed only to Memory Layer's own workflow agents) returns `400`
and leaves an `unknown_tool` receipt, as over MCP; an argument the server would reject (a wrong type, a `limit` out of
bounds) returns `400` with the reason.

`POST /v1/demo/reset` puts the sandbox back to the start of the guided demo, then ingests again and returns the ingest
report. It restores the full sample day and week in the sample capture service; empties memory.sqlite and the ledger
(receipts, consent, pause); clears the catalog, its skill and guide drafts and the workflow agents' workspace; stops
every running routine and turn; deletes approved automations (their routines, clients and grants) and proposals,
learned skills and the sandbox's install folder; deletes the assistant's conversations and switches it off; empties the
routines' log; and builds the team state and the sample teammates again from `fixtures/team_sample.json`. 400 against
anything but the sample capture service.

`POST /v1/demo/workflows/verify-tampered` → `{"workflow", "original", "changed": {"stage", "from", "to"}, "tampered"}`:
copies the refund workflow (else the first), changes one quote (an amount, else an appended word) and runs memoryd's
publish check on both with the Review agent's own access. `original` is null when it passes; `tampered` is the reason
the check refuses the copy. Nothing is saved. 400 before the agents have saved a workflow.

`POST /v1/demo/assistant/ask` `{"page"?}` → `{"chat_id", "turn_id"}`, as `POST /v1/assistant/ask` with the sample
question (`fixtures/assistant_sample.json`, `made: "by_hand"`). It goes through the assistant's own ask path with a
scripted driver: its reads go through the gate under `owner_assistant` and leave receipts, and the answer is the
hand-written one. Nothing is sent to a model: the turn's receipt has `reason: "sample_turn"`, `model: null`,
`sent_to_model: false` and a note, and the turn has `model: null` and `sample`. Everything else is as for a question
asked in the panel: the assistant must be switched on (409 `off`), and pause (409 `paused`), the grant and the one slot
(409 `busy`) apply.

The other sandbox routes are documented with their feature: `POST /v1/demo/workflows/replay` and `/record`
([The workflow agents](#the-workflow-agents)), `POST /v1/demo/skills/replay` ([Skills](#skills-skill-learning)),
`POST /v1/demo/automations/propose` and `/{id}/run` ([Automations](#automations-automate-my-work)),
`POST /v1/demo/team/suggest`, `/publish` and `/withdraw` ([Team](#team-learning-from-each-other)), and
`POST /v1/demo/team/decision`, `/draft`, `/draft/publish` and `/context` ([Projects](#projects-shared-project-context)).

`POST /v1/demo/tamper` copies the ledger, flips one receipt's decision in the copy (the first refusal, else the first
pending request), and verifies both: `{"edited_seq", "edited": "deny → allow", "copy": {"ok": false, "first_bad_seq", "detail"}, "original": {"ok": true, "count"}}`.

`POST /v1/demo/voice/transcribe` `{"workflow_id"?, "questions"?}` (voice answers) sends a stand-in recording the whole
way (receipt, sample capture service) and returns the sample transcript as `POST /v1/voice/transcribe` does; with
`workflow_id` it is also filled (the sample fill stands in for the model) and the answer gains `fill`. Nothing is saved.
Against anything but the sample capture service it is a `400`.
