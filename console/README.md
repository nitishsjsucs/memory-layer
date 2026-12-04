# Memory Layer console (v0)

The owner's window into `memoryd`: review workflows, answer agents' requests, pause, forget, read receipts, and see what
each agent can see. Two surfaces from one Vite + React 19 + TypeScript + Tailwind v4 + shadcn/ui (new-york, neutral) app:

| Route        | What                                                                          |
| ------------ | ----------------------------------------------------------------------------- |
| `#/popover`  | Menu-bar popover (360×520): status, pause, pending consent, last 5 receipts    |
| `#/`         | Home: what needs you, what your agents got today, whether it is working        |
| `#/workflows`| Workflows: the catalog (sharing, evidence, review one by one), the workflow agents, a day |
| `#/memory`   | Memory: search, day timeline, results, "See as" agent lens, Forget a chosen range |
| `#/agents`   | Agents: one page per outside agent (grants, temporary access, requests, receipts, See as); `?view=requests` lists every request |
| `#/receipts` | Receipts: filters (agent, whose, decision, workflow, request), detail sheet, chain verification |
| `#/skills`   | Skills: what the skill learner drafted, drafts made from workflows, installed skills, the learner itself |
| `#/automations` | Automations: the automation finder, its proposals, and the automations you approved (each with its test runs) |
| `#/team`     | Team: you and your spaces, the scan, the library of what teammates shared, a comparison with suggestions, what you shared, members |
| `#/projects` | Projects: your projects (a name and a scope), what teammates published for each, your notes, the project agent's drafts |
| `#/consent`  | Opens Agents' list of requests (kept for old links)                            |

Beside every screen: the assistant panel (the top bar's button, or ⌘J / Ctrl+J), which answers questions about your
memory and workflows once you switch it on after reading what it sends where. Above every screen: a banner when memoryd
is unreachable, or, while memoryd's policy file is invalid, the policy banner (`PolicyBanner` in
`src/components/status.tsx`): what is wrong, the file's path, since when, what has stopped, and that it clears by itself
once the file is valid. It cannot be dismissed. Home's "Needs you" lists the policy file first while it is invalid, and
the popover shows the banner in short.

Links carry state in the query: `#/memory?day=&m=<ref>&agent=&purpose=` (a moment, optionally through an agent's lens),
`#/agents?agent=<id>&request=<consent id>`, `#/receipts?seq=<n>` (one receipt open), `#/workflows?wf=<id>&review=1`.

Everything is bundled (fonts included). The only network calls go to memoryd on `127.0.0.1`.

## Run it in the browser

```bash
cd console
pnpm install
```

**Against memoryd's dev sandbox** (sample capture service + seeded data, on port 7341, data in `~/.memorylayer-dev`). This
is also the way to try the console without real capture: it runs entirely on this Mac.

```bash
# terminal 1, project root
uv run memoryd dev
# terminal 2
cd console && MEMORYLAYER_HOME=~/.memorylayer-dev pnpm dev
# http://127.0.0.1:5173/#/
```

**Against a real memoryd** (`uv run memoryd serve`, data in `~/.memorylayer`): just `pnpm dev`.

The dev server proxies `/v1` and `/health` to `http://127.0.0.1:${MEMORYLAYER_PORT:-7341}` and adds
`Authorization: Bearer <token>`, reading `${MEMORYLAYER_HOME:-~/.memorylayer}/run/console.token` fresh on every request
(memoryd rewrites it on each start). The browser code never sees the token. `pnpm preview` serves the production build
with the same proxy.

If memoryd is down or the token is wrong, the console says so (banner, offline status) and keeps retrying every 3 s.

## Checks

```bash
pnpm exec tsc --noEmit   # or: pnpm typecheck
pnpm build
```

## Tauri shell

`src-tauri/` holds the Tauri 2 menu-bar shell. It builds with Rust 1.100 and Tauri 2.13. It was run on macOS 26
(Apple silicon) against `memoryd dev` on 2 Dec 2026: the app starts, sits in the menu bar with no Dock icon, and its
web views fetch the console token through `console_auth` and call memoryd directly.

What it does:

- Tray (menu-bar) icon. Left click toggles the `popover` window, placed with tauri-plugin-positioner's `TrayCenter`;
  right click shows Open console / Quit. The popover hides when it loses focus.
- Two windows, both hidden at start: `main` (`#/`, 1280×800; closing it only hides it) and `popover` (`#/popover`,
  360×520, no decorations, always on top, skips the taskbar).
- `console_auth` command: reads `${MEMORYLAYER_HOME:-~/.memorylayer}/run/console.token` and returns
  `{base: "http://127.0.0.1:<port>", token}`. The web code calls `base + path` with the bearer header and re-reads the
  token after a 401. `show_main` and `hide_popover` commands back the popover's "Open console" button.
- macOS `ActivationPolicy::Accessory` (no Dock icon). CSP allows `connect-src http://127.0.0.1:7341` only, so a
  memoryd on another port needs the CSP changed too.
- `src-tauri/Info.plist` is merged into the app's own: it holds `NSMicrophoneUsageDescription`, the sentence macOS shows
  the first time a workflow's questions are answered by voice. Not yet tried in the app: whether macOS asks, and whether
  the web view allows `getUserMedia` there.

Run it (needs `rustup` and the Xcode command-line tools):

```bash
cd console
MEMORYLAYER_HOME=~/.memorylayer-dev pnpm tauri dev   # with `uv run memoryd dev`; drop the variable for a real memoryd
```

`pnpm tauri dev` starts the Vite dev server itself, then the app; look for the icon in the menu bar. If Vite is already
running on 5173, run the compiled app directly instead:
`MEMORYLAYER_HOME=~/.memorylayer-dev src-tauri/target/debug/memory-layer-console`.

For a standalone `.app`, generate the icon set first: `pnpm tauri icon src-tauri/icons/icon.png`, then `pnpm tauri build`.
This has not been tried yet. The output goes to `src-tauri/target/release/bundle/macos`, and a release build needs
another 1 to 2 GB of disk.

`src-tauri/icons/tray.png` (44×44 template image) and `icon.png` (512×512) are generated placeholders.

## Layout

```
console/
  vite.config.ts              dev/preview proxy that injects the console token
  src/App.tsx                 picks the popover or the console window; both load on demand
  src/console.tsx             the console window: layout, one lazy screen at a time, the tour when open
  src/screens.tsx             the screens: path, nav label, icon, badge, lazy component (add a screen here)
  src/lib/api/                typed client: transport.ts (Tauri or browser), then one file per domain
                              (status, home, memory, agents, policy, receipts, consent, workflows, workflow-agents, demo);
                              `import { api } from "@/lib/api"` gets all of it
  src/lib/use-async.ts        data hook: last good data, out-of-order protection, identical answers keep identity
  src/lib/live.ts             invalidation topics (named after memoryd's event kinds) and the window's one event
                              stream (GET /v1/events): live / connecting / down, `useLiveState()`
  src/lib/app-data.tsx        shared store: /v1/status (30 s safety net while the stream is live, 3 s while it is
                              down), pending consent, agents, policy; selector hooks; turns status changes into topics
  src/lib/tauri.ts            guarded Tauri calls (no-ops in the browser)
  src/views/popover.tsx       menu-bar popover
  src/views/console-layout.tsx  sidebar (from screens.tsx) + top bar (status, pause, forget); the status badge opens
                              a popover with moments, last ingest, how updates arrive and capture details
  src/views/home.tsx          Home: one read of GET /v1/home, refetched only on its topics
  src/views/memory/           Memory screen: timeline (and range choice for Forget), results, see-as lens
  src/views/workflows/        Workflows screen, one file per panel
  src/views/agents/           Agents screen: the list, one agent's page, every request, the connect dialog
  src/views/receipts.tsx      Receipts screen
  src/views/skills/, automations/, team/, projects/   the Skills, Automations, Team and Projects screens
  src/views/assistant/        the assistant panel: dock, disclosure, conversation, list of conversations
  src/components/             states (loading, error, stale), confirm dialog, consent card, receipt sheet, Forget dialog
                              (preview, confirm, result), status, bits; path.tsx shows every folder path (`~`, middle
                              shortened, full path on hover and to screen readers, a copy button)
  src/components/frames/      the screenshot behind a moment (owner only): thumbnail, enlarge (Fit/100%/200%), states,
                              a step's frames with move and hide, the Memory panel's frame; at most 3 load at once
  src/components/ui/          shadcn/ui components
  src/tour/                   guided demo (store.ts is the only part loaded before it opens)
  scripts/tour-check.mjs      runs every guided-demo step against a live sandbox, without a browser
  src-tauri/                  Tauri 2 menu-bar shell
```

Data rules: memoryd's field names are kept exactly as sent; names the console invents are camelCase. A screen fetches
with `useAsync(fn, deps, { refreshOn: [topics] })` and refetches only when one of its topics is invalidated. Topics
come from memoryd's event stream (`GET /v1/events`, docs/control-api.md): each event invalidates its kind, and every
connect or reconnect invalidates everything once. The stream is read with `fetch`, so it carries the same bearer
header as every other call and the token never goes in a URL. While the stream is live the status is polled every
30 s as a safety net for what memoryd does not announce (agents, policy, capture health); while it is down the status
is polled every 3 s and diffed into topics, as before. The top bar says which (Live, or Updates every 3 s). Every panel
shows a loading, empty and error state, and says when what it shows is not current. An empty state offers one next
action, and a sentence that names another screen links to it.

Width rules: the top bar is a container (`@container/top`) and stays on one line; labels turn screen-reader-only as it
narrows, and the status details move into its popover. `<main>` is a container too (`@container/main`), so screens lay
out by the room they actually get, with or without the assistant panel; use `@3xl/main:` and friends, not `md:`/`lg:`,
inside a screen (dialogs keep `sm:`). Every responsive grid under `src/views` has a base `grid-cols-1` before its
container-query columns, so the narrowest width has a defined layout too. `PageHeader` puts its actions under the title
when they do not fit. The assistant
panel opens at its narrowest width (340 px), remembers a wider one, and stays closed after a reload unless it was open
in the same window session (sessionStorage).

Sample runs: memoryd marks every replayable fixture `made: "recorded"` (a real model run) or `"by_hand"` (written by
hand), and the console labels its replay buttons "recorded run" or "sample run" from that (`sampleRunLabel`).

## Workflows

`src/views/workflows/` holds the screen. `catalog.tsx` lists the workflows the agents keep (`GET /v1/workflows`);
`detail.tsx` shows one: `header.tsx` (trigger, outcome, whether it is shared and why, what Forget, an exclusion or
retention took from it, the evidence grade, review status, archive, Markdown export), `steps.tsx` (the procedure and the
exact quote each step was verified against, or why there is none, and the frames of the step's evidence), `review-bar.tsx` (review one after another: R, E, N),
`markers.ts` (those notes in words, shared with Home), `insights.tsx` (time per run, bottlenecks, variations),
`variables.tsx` (inputs and outputs: the owner's variables, the agents' suggestions, step text with variables as
named chips, and making one from selected text or, from the keyboard, in its dialog), `questions.tsx` (answers and
corrections for the agents), `reuse.tsx` (skill and guide drafts; Install says where it
writes first) and `history.tsx` (earlier versions). `agents-panel.tsx` shows the four workflow agents at work (activity,
drafts and their handoffs, refused saves), with Update now, Stop, the model, automatic updates and "About your work".
The first start on a Mac asks first and says what is sent where (`run-button.tsx`). `day.tsx` shows one day as work
sessions named by workflow, with stars. `use-workflow-agents.ts` follows the `routine` and `catalog` events (and, during
a run, `receipt`, until memoryd publishes `routine`), polling every 2 s only while the event stream is down.

## Guided demo

`src/tour/` holds the guided demo: one main path (26 steps in 18 chapters) and nine use cases under "More" (12 steps),
on the live sandbox (`uv run memoryd dev --open`). The run sheet is [docs/demo-runbook.md](../docs/demo-runbook.md).

- **The script:** `steps.tsx`, one entry per step: `chapter`, `title`, `body` (at most three short sentences), `note`
  (one presenter note), `route` (the screen, or a function of what earlier steps found), `spot` (a `data-tour`
  attribute to spotlight), and `run`, the live action: the real call, through the same API the screen's buttons use.
  `onEnter` and `leave` open and close the assistant panel for its chapter. `MAIN` and `MORE` are the two lists.
- **Setup and waits:** `ensure.ts`. A chapter entered alone sets up what it needs (`ensureCatalog` replays the agents'
  run at full speed, `ensureReviewed`, `ensureConsent`, `ensureShared`), and says so in the panel as a fact starting
  "The tour …". Every wait is `until(what, probe, maxMs)`: bounded (30 s by default, 1 minute for a sample run, 2 for
  the replay, 4 for a run started elsewhere) and failing with a sentence that names what did not happen. Every step that makes a call first resumes memory if it is
  paused (`ensureResumed`, which says so), so a later step's call or sample run never meets a paused sandbox.
- **What the panel shows:** `results.tsx`: facts first, then each agent call (who asked what, under which grant, the
  decision, the items, the receipt line with masked values highlighted), then anything else the step returns.
- **The overlay:** `tour.tsx` draws the spotlight and the step panel (a non-modal `role="dialog"`), places the panel in
  the first corner the spotlight leaves free, and has the chapter menu (the step title). → and ← move between steps
  unless a text field, a control that uses arrows or another dialog has focus; Enter does not advance; P or the Notes
  button shows the presenter notes (hidden by default, kept for the window in `sessionStorage`); Esc closes. A failed
  step shows its error and Retry. "1. Home" resets the sandbox; the last main step offers Start over. The panel takes
  focus when the tour opens and gives it back when it closes; transitions are off under reduced motion.
- **Availability:** the "Guided demo" button appears only when `/v1/status` reports `demo: true`. `?tour` in the URL
  starts the tour on load.
- **Checking it:** `MEMORYLAYER_PORT=<port> MEMORYLAYER_HOME=<sandbox home> node scripts/tour-check.mjs [main|cold|more|all]`
  loads the same `steps.tsx` through Vite, runs every step's `run` against the sandbox in order (and each chapter alone
  on a fresh reset), checks what each step must show, and checks that every `spot` exists in the console's code.
