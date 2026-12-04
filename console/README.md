# Memory Layer console (v0)

The user's window into `memoryd`: approve consent requests, pause access, read receipts, and see what each agent can see.
Two surfaces from one Vite + React 19 + TypeScript + Tailwind v4 + shadcn/ui (new-york, neutral) app:

| Route        | What                                                                          |
| ------------ | ----------------------------------------------------------------------------- |
| `#/popover`  | Menu-bar popover (360×520): status, pause, pending consent, last 5 receipts    |
| `#/`         | Memory: search, day timeline, results, "See as" agent lens                     |
| `#/agents`   | Agents: grants, temporary access, last request, connect, revoke                |
| `#/receipts` | Receipts: filters, detail sheet, chain verification                            |
| `#/consent`  | Consent: pending requests and history                                          |

Everything is bundled (fonts included). The only network calls go to memoryd on `127.0.0.1`.

## Run it in the browser

```bash
cd console
pnpm install
```

**Sample data, no backend:**

```bash
pnpm dev
# http://127.0.0.1:5173/?mock=1#/          console
# http://127.0.0.1:5173/?mock=1#/popover   popover
```

Mock mode (`src/lib/mock.ts`) answers every endpoint in `docs/control-api.md` in-process with an invented developer's day
(today and yesterday, local time). State such as pause and consent decisions resets on reload.

**Against memoryd's dev sandbox** (sample capture service + seeded data, on port 7341, data in `~/.memorylayer-dev`):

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
web views fetch the console token through `console_auth` and poll memoryd directly.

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
  vite.config.ts            dev/preview proxy that injects the console token
  src/lib/api.ts            typed client for every endpoint; picks mock / Tauri / browser transport
  src/lib/mock.ts           in-process memoryd for ?mock=1
  src/lib/app-data.tsx      shared 3 s polling of /v1/status and pending consent
  src/lib/tauri.ts          guarded Tauri calls (no-ops in the browser)
  src/views/popover.tsx     menu-bar popover
  src/views/console-layout.tsx  sidebar + top bar (status, pause)
  src/views/memory/         Memory screen: timeline, results, see-as lens
  src/views/{agents,receipts,consent}.tsx
  src/components/           consent card, receipt sheet, status, shared bits
  src/components/ui/        shadcn/ui components
  src-tauri/                Tauri 2 menu-bar shell
```

## Workflows

`src/views/workflows.tsx` is the catalog the workflow agents keep (`GET /v1/workflows`): each workflow's trigger and
outcome, steps with their procedure and the exact quote each was verified against, time per run, variations,
bottlenecks, open questions you can answer, corrections for the agents, review status, archive, earlier versions,
Markdown export, and skill and guide drafts. `workflow-agents.tsx` shows the four agents at work (live activity, the
drafts and their handoffs, refused saves), with Update now, Stop, the model, automatic updates and "About your work".
`workflow-day.tsx` shows one day as work sessions named by workflow, with stars. In mock mode the screen says workflows
are not available.

## Guided demo

`src/tour/` holds a click-through tour of every use case. It runs on the live sandbox (`uv run memoryd dev --open`), which starts everything and opens it.
- **The script:** `steps.tsx`, one entry per step. Each step has a title, explanation, screen (`route`), spotlight target (`spot`, a `data-tour` attribute) and an optional live action (`run`).
- **The overlay:** `tour.tsx` draws the spotlight and the step panel, renders agent answers with masked values highlighted
  (workflow and day answers in their own layout), and has a chapter menu.
- **Availability:** the "Guided demo" button appears only when `/v1/status` reports `demo: true`. `?tour` in the URL starts the tour on load.
