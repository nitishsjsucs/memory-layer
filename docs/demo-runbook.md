# Demo run sheet (prototype, 3 Dec 2026)

About 12 minutes. Everything here runs on the sample capture day (`fixtures/capture_day.json`), which always lands on
today, ending 20 minutes before you start. Nothing reads your real screen.

## 15 minutes before

Open three terminal tabs in `~/Developer/projects/memory-layer`, with the font enlarged for the room.

```bash
# tab 1: sample capture day + memoryd on :7341, fresh sandbox, 5 seeded requests and 1 consent request
uv run memoryd dev
```

```bash
# tab 2: the menu-bar app (Memory Layer icon in the menu bar), against the sandbox
cd console && MEMORYLAYER_HOME=~/.memorylayer-dev pnpm tauri dev
```

```bash
# tab 3: free, for `memoryd demo` and `memoryd try`
uv run memoryd demo        # dry run once now; it uses its own throwaway data folder
```

Click the menu-bar icon once to check the popover opens. Check that `claude mcp get memory-layer` says Connected. The seeded consent request expires after 10 minutes. To get a
fresh card at any time, run `uv run memoryd try claude_desktop coding_help`.

Fallbacks:
- **The menu-bar app won't start:** run `cd console && MEMORYLAYER_HOME=~/.memorylayer-dev pnpm dev`, then open `http://127.0.0.1:5173/#/popover` and `#/` in a browser.
- **memoryd won't start either:** open `http://127.0.0.1:5173/?mock=1#/` (no backend needed).

## 1. The problem (1 min, slides)

Agents get more useful with memory of what you saw and heard. But a whole-screen memory holds your bank page, your
messages and your secrets, and today's tools hand all of it to any agent that asks. The question is how an agent gets
only what one task needs, how you stay in control, and how you can prove what it got.

## 2. Architecture (1 min)

**Pipeline:** the capture service (Rust, local) → `memoryd` → agents over MCP (Claude Code, Cursor, Claude Desktop).

`memoryd` is the privacy gate. It keeps its own index, and every request declares a purpose. You control it from the console in the menu bar.

Four ideas to name:
- **Purpose-bound grants, compiled into the search query:** the scope applies before ranking, not as a filter afterwards.
- **Minimisation:** item and character budgets, only the granted fields, and masking applied twice (before storage and on release).
- **Consent:** out of band and time-limited.
- **Receipts:** hash-chained, so any edit is detectable.

## 3. Live: one terminal run tells the whole story (3 min)

```bash
uv run memoryd demo
```

Talk through the steps as they print:

0. **Ingest:** 17 moments stored. 1Password was never stored, and the webhook secret and card number were masked before storage.
1. **Cursor, coding help:** 5 short snippets from the terminal, editor, GitHub and Stack Overflow. The Slack message, the Stripe dashboard, the bank page and Mom's text all matched but were withheld; Cursor gets only one fixed note saying so.
   - 1b. The `.env` secret comes back as `[API_KEY]`.
   - 1c. "My payment callback kept getting rejected" shares no words with the error, yet semantic search finds it,
     still inside the coding scope.
2. **Claude Desktop asks the same thing:** it has no standing grant, so it gets **consent pending**. Nothing was searched.
3. **The user approves "once":**
   - 3b. Claude Desktop gets the narrower consent scope: terminal and editor only, `.env` windows hidden, 3 snippets.
   - 3c. It asks again; the one-time approval is used up.
   - 3d. The user denies, and the agent is told not to nag for an hour.
4. **Meeting recap:** audio only. Emails and phone numbers are masked.
5. **An unregistered agent:** denied.
6. **Pause from the menu bar:** every request is denied, and nothing is searched.
7. **Lens:** looking at the day as Cursor, 7 moments are visible and 10 hidden, each with a reason.
8. **`my_access`:** an agent can see what it holds and what it may request, never other agents' grants.
9. **Receipts:** references, counts and a hash of the query. Never the text.
10. **Tamper test:** edit one receipt and verification fails at that receipt.

## 4. Live: the console and menu bar (4 min)

1. Click the menu-bar icon.
   - Show the **consent card**: Claude Desktop wants Coding help, with the scope in plain English.
   - Click **Preview what it would see**: 4 of 17 moments, plus why the rest are hidden.
2. Click **Allow once**. Then in tab 3:
   ```bash
   uv run memoryd try claude_desktop coding_help
   ```
   It is allowed, through the consent. Run it again and it gets a new consent request; the card reappears.
3. Click **Open console**. On the **Memory** screen:
   - Today's timeline and the moments list.
   - Click **See as → Cursor · Coding help**, then search `webhook deploy failed`.
   - Hidden moments are hatched, with their reasons (*App not allowed*, *Site not allowed*).
   - The side panel shows exactly what Cursor would receive.
4. **Receipts:** click **Verify chain** to see "Chain intact" and the head hash.
5. **Agents:** show standing grants and temporary access. The Connect dialog shows a token once, with ready-made configs for Claude Code, Cursor and Claude Desktop.
6. **Pause → 15 minutes** in the menu bar, then:
   ```bash
   uv run memoryd try cursor coding_help
   ```
   It is denied with `paused`. Pause also stops the capture service's recording, though on the sample day there is
   no real recording to stop. Resume afterwards.

## 4b. Live: a real agent, Claude Code (2 min)

Claude Code is connected to the sandbox's Memory Layer for this project folder only (`claude mcp get memory-layer`),
with a standing `coding_help` grant in `policy/policy.yaml`. In tab 3:

```bash
claude      # from ~/Developer/projects/memory-layer
```

Ask: *"My webhook deploy failed earlier today. Use the memory-layer tools (purpose coding_help) to look at what I saw on
screen, then tell me what went wrong and how it was fixed."*

It calls `search_memory` once and gets 5 snippets. It explains the signature error and the fix (PR #318, tests passing), and
says unprompted that some matches were outside its access. The secret and an email arrive masked. Then open
**Receipts** in the console: a `claude_code` row shows 5 released, 9 withheld, and `API_KEY 1, EMAIL 1` masked. The
answer takes 20–40 s.

## 5. Evidence (2 min)

```bash
uv run pytest -q                       # 106 tests
uv run memoryd eval                    # 5 systems x 56 queries: leaks, recall, latency (docs/eval/report.md)
uv run pytest tests/test_scope.py -v   # SQL scope = Python oracle on 300 random grants; the crowding case
uv run memoryd demo --retrieval capture  # the same demo on the Phase 0 post-filter baseline
```

The crowding test is the evaluation in miniature. Picture 200 recent matches on a disallowed site and one older match on
an allowed one:
- **Filtering afterwards** (the baseline) returns nothing, because the page of results fills with disallowed matches.
- **Compiling the scope into the query** finds the allowed one.

## 6. Status and next (1 min)

Built and working:
- `memoryd` (gate, own index, consent, pause, lens, receipts, Control API).
- Console v0 and the menu-bar app (Tauri 2).
- A real agent: Claude Code answers through `memoryd` over MCP.
- 79 tests.
- The capture service, built from source at a pinned commit (release build, 8 minutes), with a locked-down launcher (`capture/run.sh`). It has not recorded real data yet. Don't run `capture-service --version` on stage: it prints the original project's name.

Next:
- Strip the capture service's agent and cloud code from the build. It already runs on real data, with banks, webmail
  and password managers never recorded, and Pause stops it.
- Connect Cursor and Claude Desktop: `memoryd connect <agent> --install cursor|claude-desktop` (Claude Desktop goes
  through `memoryd bridge`, a local stdio server; the bridge is tested end to end, the live app is not yet).
- Embeddings with sqlite-vec.
- Retention and delete-range.
- Packaging.
- The Phase 3 evaluation: leakage canaries, push-down vs post-filter, overhead, usability.

## Don't claim

- That real screen capture is feeding the demo. It is the sample day.
- That the live Claude Desktop app was tested. The `memoryd bridge` it uses is tested end to end; the app itself isn't.
- Windows support, embeddings or semantic search.
