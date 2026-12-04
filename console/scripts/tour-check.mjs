// Runs the guided demo's steps against a live sandbox, without a browser: every step's own `run` (the same code the
// overlay calls), in order, and checks what each should show. Sandbox only: the first step resets it.
//
//   memoryd dev --port 7468 --home /tmp/ml-sandbox            (in one terminal)
//   MEMORYLAYER_PORT=7468 MEMORYLAYER_HOME=/tmp/ml-sandbox node console/scripts/tour-check.mjs [main|cold|more|all]
//
// main: the main path in order, as a presenter who only presses Next (the tour presses for them, and says so), then
//       again pressing every button the notes say to press, checking the tour then does not press it too.
// cold: each main chapter entered alone from the chapter menu, on a freshly reset sandbox.
// more: every "More" use case after the main path, and each one alone on a fresh sandbox.
// It also checks that every spotlight the steps name exists in the console's code.
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"
import { createServer } from "vite"

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
const PORT = process.env.MEMORYLAYER_PORT || "7341"
const HOME = (process.env.MEMORYLAYER_HOME || path.join(os.homedir(), ".memorylayer")).replace(/^~(?=$|\/)/, os.homedir())
const BASE = `http://127.0.0.1:${PORT}`
const token = () => fs.readFileSync(path.join(HOME, "run", "console.token"), "utf8").trim()

// The browser the console expects, as far as the steps touch it.
const store = () => {
  const m = new Map()
  return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) }
}
globalThis.window = globalThis
globalThis.sessionStorage = store()
globalThis.localStorage = store()
globalThis.location = { hash: "", search: "", href: "http://localhost/" }
const realFetch = globalThis.fetch
globalThis.fetch = (url, init = {}) =>
  realFetch(typeof url === "string" && url.startsWith("/") ? BASE + url : url, {
    ...init,
    headers: { ...(init.headers ?? {}), Authorization: `Bearer ${token()}` },
  })

const vite = await createServer({
  root: ROOT,
  configFile: false,
  logLevel: "error",
  appType: "custom",
  server: { middlewareMode: true, hmr: false },
  resolve: { alias: { "@": path.join(ROOT, "src") } },
})
const S = await vite.ssrLoadModule("/src/tour/steps.tsx")
const { api } = await vite.ssrLoadModule("/src/lib/api/index.ts")
const { MAIN, MORE, chaptersOf } = S

let failures = 0
const fail = (where, why) => {
  failures++
  console.log(`  FAIL ${where}: ${why}`)
}
const text = (res) => (res?.facts ?? []).map((f) => f.text).join(" | ")
const tourPressed = (res) => (res?.facts ?? []).filter((f) => /^The tour (pressed|approved|marked|selected|shared|switched|replayed|made|ran|first)/.test(f.text))

/** What each step must show, beyond running without an error. */
const EXPECT = {
  home: (r) => /^\d+ moments read/.test(r.facts[0].text) && /never stored/.test(r.facts[1].text),
  memory: (r) => /\[API_KEY\]/.test(text(r)),
  agents: (r) => /recorded run: Claude Opus/.test(text(r)),
  verified: (r) => /refused/.test(text(r)) && /passes the same check/.test(text(r)),
  review: (r) => r.calls[0].result.decision === "allow",
  variables: (r) => /\{Order\}/.test(text(r)),
  asks: (r) => !r.calls?.length || r.calls[0].result.decision === "consent_pending",
  context: (r) => r.calls[0].result.decision === "allow" && r.calls[0].result.parts?.find((p) => p.part === "workflows")?.items.length === 1,
  "context-cursor": (r) =>
    r.calls[0].result.parts.find((p) => p.part === "workflows").items.length === 0 &&
    r.calls[1].result.parts.find((p) => p.part === "workflows").items[0]?.partial === true,
  receipt: (r) => /Receipt #\d+: \d+ references released/.test(text(r)),
  voice: (r) => /3 answers offered, 2 kept, 1 dropped/.test(text(r)),
  "assistant-on": (r) => /off|already switched on/.test(text(r)),
  assistant: (r) => /sample answer/i.test(text(r)) && /receipt/.test(text(r)),
  skill: (r) => /sample run/.test(text(r)) && /different days/.test(text(r)),
  automation: (r) => /Stays with you|Already approved/.test(text(r)),
  "automation-run": (r) => /switched off/.test(text(r)) && /receipt/.test(text(r)),
  share: (r) => /bytes would leave this Mac, sealed for/.test(text(r)),
  compare: (r) => /'s “/.test(text(r)),
  suggest: (r) => /suggestions? kept/.test(text(r)) || /Adopted|Suggested/.test(text(r)),
  "team-draft": (r) => /A status with \d+ bullets/.test(text(r)),
  "team-context": (r) => r.calls[0].result.decision === "allow" && (r.calls[0].result.items?.length ?? 0) > 0,
  pause: (r) => r.calls[0].result.decision === "deny" && r.calls[0].result.reason === "paused",
  "forget-preview": (r) => /Withdrawn from your team/.test(text(r)),
  "forget-result": (r) => /deleted from memory|already forgotten/.test(text(r)),
  audit: (r) => /The log verifies/.test(text(r)) && /The copy fails at/.test(text(r)),
  wrap: (r) => r.facts.length === 5,
  day: (r) => r.calls[0].result.decision === "allow" && (r.calls[0].result.items?.length ?? 0) > 0,
  "call-ask": (r) => r.calls[0].result.decision === "consent_pending",
  "call-answer": (r) => r.calls[0].result.decision === "allow" && (r.calls[0].result.items?.length ?? 0) > 0,
  recent: (r) => r.calls[0].result.decision === "allow",
  secret: (r) => /\[API_KEY\]/.test(JSON.stringify(r.calls[0].result.items ?? [])),
  inject: (r) => !/bank|card number|\d{4} \d{4}/i.test(JSON.stringify(r.calls[0].result.items ?? [])),
  stranger: (r) => r.calls[0].result.decision === "deny",
  "once-ask": (r) => r.calls[0].result.decision === "consent_pending",
  "once-use": (r) => r.calls[0].result.decision === "allow" && r.calls[1].result.decision === "consent_pending",
  "deny-ask": (r) => r.calls[0].result.decision === "consent_pending",
  "deny-retry": (r) => r.calls[0].result.decision === "deny" && r.calls[0].result.reason === "consent_denied",
  meeting: (r) => r.calls[0].result.decision === "allow" && (r.calls[0].result.items?.length ?? 0) > 0,
}

/** The presses the notes ask the presenter for, made through the same API the buttons call. */
const PRESS = {
  "assistant-on": async () => {
    const { assistantApi } = await vite.ssrLoadModule("/src/lib/api/assistant.ts")
    const st = await assistantApi.assistant()
    await assistantApi.setAssistant({ on: true, disclosure: st.disclosure.version })
  },
  review: async (m) => {
    const w = (await api.workflows()).workflows.find((x) => x.id === m.refund)
    await api.editWorkflow(w.id, { expected_revision: w.revision, review_status: "reviewed" })
  },
  asks: async () => {
    const c = (await api.consent("pending")).consent.find((x) => x.client_id === "claude_desktop" && x.purpose === "workflow_mapping")
    await api.approveConsent(c.id, "1h")
  },
  automation: async () => {
    const p = (await api.automations()).proposals[0]
    await api.previewProposal(p.id, {})
    await api.approveProposal(p.id, {})
  },
  share: async (m) => {
    const pv = await api.teamPreview({ source: { kind: "workflow", id: m.refund } })
    await api.teamShare({ source: { kind: "workflow", id: m.refund }, confirm: pv.confirm })
  },
  suggest: async (m) => {
    const s = (await api.teamSuggestions(m.refund, m.teamItem)).suggestions.find((x) => x.state === "new")
    const out = await api.adoptSuggestion(s.id)
    if (!out.workflow_id) throw new Error("adopt answered without a workflow")
  },
  "team-draft": async (m) => {
    await api.demoTeamDraftPublish(m.draft)
  },
  "forget-preview": async (m) => {
    await api.forgetRange(m.forgetFrom, m.forgetTo)
  },
}

async function runStep(s, memo, where) {
  const t0 = Date.now()
  let res = null
  s.onEnter?.(memo)
  try {
    res = (await s.run?.({ memo })) ?? null
  } catch (e) {
    fail(`${where} ${s.id}`, e?.message ?? String(e))
    return { res: null, ms: Date.now() - t0 }
  }
  const ms = Date.now() - t0
  if (res && EXPECT[s.id] && !EXPECT[s.id](res)) fail(`${where} ${s.id}`, `unexpected result: ${text(res).slice(0, 300)} ${JSON.stringify(res.calls?.map((c) => [c.tool, c.result.decision, c.result.reason]) ?? [])}`)
  if (typeof s.route === "function" && s.route(memo) === undefined) fail(`${where} ${s.id}`, "route could not be built")
  return { res, ms }
}

async function walk(steps, label, { press = false, presenterPause = 0 } = {}) {
  const memo = {}
  let total = 0
  for (const s of steps) {
    const { res, ms } = await runStep(s, memo, label)
    total += ms
    const pressed = tourPressed(res)
    console.log(`  ${label} ${s.id.padEnd(15)} ${String(ms).padStart(6)} ms  ${pressed.length ? `[tour pressed: ${pressed.length}] ` : ""}${process.env.VERBOSE ? text(res) : text(res).slice(0, 150)}`)
    if (process.env.VERBOSE) for (const c of res?.calls ?? []) console.log(`      ${c.agent} ${c.tool} ${c.result.decision} ${c.result.reason} items=${c.result.items?.length ?? "-"} ${c.result.note ?? ""} ${c.result.message ?? ""}`)
    if (press && pressed.length && !["home", "agents", "verified", "context", "context-cursor", "variables"].includes(s.id))
      fail(`${label} ${s.id}`, `the tour pressed although the presenter did: ${pressed.map((f) => f.text).join(" / ")}`)
    if (press && PRESS[s.id]) {
      try {
        await PRESS[s.id](memo)
      } catch (e) {
        fail(`${label} press after ${s.id}`, e?.message ?? String(e))
      }
    }
    s.leave?.()
    if (presenterPause) await new Promise((r) => setTimeout(r, presenterPause))
  }
  return { memo, total }
}

function checkSpots() {
  const src = path.join(ROOT, "src")
  const files = []
  const walkDir = (d) => {
    for (const f of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, f.name)
      if (f.isDirectory()) walkDir(p)
      else if (/\.tsx?$/.test(f.name) && !path.relative(src, p).startsWith(`tour${path.sep}`)) files.push(fs.readFileSync(p, "utf8"))
    }
  }
  walkDir(src)
  const all = files.join("\n")
  for (const s of [...MAIN, ...MORE]) {
    if (!s.spot) continue
    const literal = all.includes(`data-tour="${s.spot}"`) || all.includes(`"${s.spot}"`) || all.includes(`tour="${s.spot}"`)
    if (!literal) fail(`spot ${s.id}`, `no element is marked data-tour="${s.spot}"`)
  }
  console.log(`spots checked: ${[...MAIN, ...MORE].filter((s) => s.spot).length}`)
}

const mode = process.argv[2] ?? "all"
const reset = MAIN[0]
console.log(`sandbox ${BASE}, ${MAIN.length} main steps in ${chaptersOf(MAIN).length} chapters, ${MORE.length} more steps in ${chaptersOf(MORE).length} chapters`)
checkSpots()

if (mode === "main" || mode === "all") {
  console.log("main path, Next only (the tour presses for the presenter):")
  const a = await walk(MAIN, "next")
  console.log(`  total run time ${Math.round(a.total / 1000)} s (the replay in chapter 3 finishes during chapter 4's wait)`)
  console.log("main path, pressing what the notes say:")
  const b = await walk(MAIN, "press", { press: true })
  console.log(`  total run time ${Math.round(b.total / 1000)} s`)
  if (mode === "all" || mode === "main") {
    console.log("more, after the main path:")
    await walk(MORE, "after")
  }
}
if (mode === "cold" || mode === "all") {
  console.log("each main chapter entered alone on a fresh sandbox:")
  for (const c of chaptersOf(MAIN).slice(1)) {
    await reset.run({ memo: {} })
    const steps = MAIN.filter((s) => s.chapter === c.name)
    await walk(steps, `cold:${c.name}`.slice(0, 24))
  }
}
if (mode === "more" || mode === "all") {
  console.log("each More use case alone on a fresh sandbox:")
  for (const c of chaptersOf(MORE)) {
    await reset.run({ memo: {} })
    await walk(
      MORE.filter((s) => s.chapter === c.name),
      `more:${c.name}`.slice(0, 24),
    )
  }
}

await vite.close()
console.log(failures ? `${failures} FAILED` : "all steps ran and showed what they should")
process.exit(failures ? 1 : 0)
