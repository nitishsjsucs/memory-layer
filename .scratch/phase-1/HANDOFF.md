**Resolved 2 Dec 2026, 21:30.** The console helper finished. Console v0 was checked in the browser against `memoryd dev` (consent approve, lens, receipts verify), and the report checklist is fully ticked. This note is kept for history.

# Phase 1 handoff (2 Dec 2026, written before a wifi disconnect)

## Status

The backend is done and verified. The console is part-built. The helper agent building it may have been cut off by the disconnect.

### Backend: done

- `memoryd/`: index, scope, ingest, consent, receipts, ledger, control, sampler, runtime, demo and dev.
- `uv run pytest -q` gives 74 passed and 1 skipped (by design).
- Mutation checks were caught. These were: an app rule dropped, a loose subdomain match, scope taken out of the agent query, a one-time consent ignored, and pause ignored.
- `uv run memoryd demo` and `uv run memoryd demo --retrieval capture` both run end to end over real MCP.
- `uv run memoryd dev` serves a seeded backend on :7341 with its data in `~/.memorylayer-dev`.
- The API contract is in `docs/control-api.md`. README, `.gitignore`, `doctor` and memory notes are all updated.

### Console: in progress, in `console/`

Already there:
- Vite + React 19 + TypeScript + Tailwind v4 + shadcn, set up.
- `src/lib/`: `api.ts`, `mock.ts`, `tauri.ts`, `hooks.ts`, `app-data.tsx`, `format.ts`.
- `src/components/`: `consent-card`, `receipt-detail`, `status`, `bits`, `logo`, and `ui/*`.
- `src/views/`: `popover.tsx` and `console-layout.tsx`.

Not seen yet when this note was written:
- The Memory view (timeline with the lens), and the Receipts, Agents and Consent views.
- `src-tauri/` (the Tauri 2 shell).
- `console/README.md`.
- A passing `pnpm build`.

## To resume the console

1. Check what exists now: `ls console/src/views console/src-tauri console/README.md`, then `cd console && pnpm build`.
2. If the original helper agent is still reachable, send it a message to continue. If not, start a fresh general-purpose agent with the brief below. Tell it to read the existing `console/` code first and finish it, not restart it.
3. When it's done, check the console in the built-in browser:
   - Run `uv run memoryd dev` in the background.
   - Run `cd console && MEMORYLAYER_HOME=~/.memorylayer-dev pnpm dev`.
   - Open `http://localhost:5173/#/` and `#/popover`.
   - Approve the seeded consent request.
   - Turn on the lens on the Memory screen.
   - Verify the receipt chain.
4. Run the banned-name check: the base64 pattern in the scratch `demos/validate.py`, over the repo, excluding `node_modules`.

### Brief for a fresh console agent (summary of the original)

Work only inside `console/`; the backend is finished, so don't edit anything outside it. Build against `docs/control-api.md`.

**How the console reaches memoryd**
- Vite dev proxy: `/v1` and `/health` go to `127.0.0.1:${MEMORYLAYER_PORT||7341}`. Add `Authorization: Bearer <token>`, reading the token fresh on each request from `${MEMORYLAYER_HOME||~/.memorylayer}/run/console.token`.
- Tauri: `invoke('console_auth')` returns `{base, token}`.
- `?mock=1` switches to the mock data.
- Poll status and pending consent every 3 s.

**Views**
- **Popover** (`#/popover`, 360×520):
  - Status line.
  - Pause menu: 15 min, 1 h, until resumed; plus Resume.
  - Consent cards: scope lines, Allow once / 1 hour / Today / Deny, and a preview via `/v1/consent/{id}/preview`.
  - Last 5 receipts.
  - Open console.
- **Console** (`#/`): shadcn sidebar with Memory, Agents, Receipts and Consent.
  - **Memory:** search, a day timeline of moments as ticks coloured by source (scrub and hover preview), and a results list. The "See as agent" lens takes agent × purpose and calls `POST /v1/lens`:
    - It dims hidden moments, labelled with their reason.
    - A side panel shows the scope lines plus "What <agent> would receive" (items and note) and the counts.
    - When the answer is `would_ask`, label the panel "if you approve".
  - **Receipts:** table newest first, filters, a detail sheet, and Verify chain.
  - **Agents:** cards with grants, temporary consents and last request; a Connect dialog (token shown once, plus snippets); Revoke with a confirmation.
  - **Consent:** pending cards and a history table.

**Look**
- Use the "A + B" design: A's shadcn structure plus B's timeline and lens on the Memory screen.
- Reference: the scratch session's `mockups/console-ab.html` and `mockups/console-src/` (`mem.js`, `ab.css`, `data.js`).
- Light and dark, compact.
- No CDN or network calls except to memoryd.

**Tauri 2 shell in `console/src-tauri/`**
- Tray icon toggles a borderless popover window, placed at TrayCenter by the positioner plugin and hidden on blur.
- A main window that starts hidden.
- A `console_auth` command.
- Accessory activation policy.
- CSP `connect-src http://127.0.0.1:7341`.
- There is no Rust toolchain on this machine, so it can't be compiled: don't install one, and mark the shell as untested.

**Rules**
- Never name the upstream capture project; call it "the capture service".
- `pnpm build` and `tsc` must pass.
- Write `console/README.md`.
- Report contract ambiguities; don't change the backend.

## Also left for the main session

- Report doc (https://claude.ai/artifact/7eHcJA4WMHxDJt3EbzNhAd, rev 18): tick the Phase 1 checklist items (list id `me0n3m3reb5.9392`) for Yashwanth (`.9393`), Nitish (`.9495`) and Shilpa (`.9655`). Tick All (`.9803`) only once the console is verified. Then add a "Phase 1 status (2 Dec)" paragraph after the list.
- Final summary to the user. Include that the Tauri shell is not compiled (no Rust toolchain) and ask whether to install Rust.
