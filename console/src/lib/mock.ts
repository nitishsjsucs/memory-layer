// In-process stand-in for memoryd, enabled with `?mock=1`. It answers every endpoint in
// docs/control-api.md with the same shapes, from an invented developer's day (today and yesterday,
// in local time). State (pause, consent decisions, agents) lives in memory and resets on reload.

import {
  ApiError,
  type Agent,
  type Consent,
  type ConsentDuration,
  type ConnectResult,
  type HiddenReason,
  type LensItem,
  type LensMoment,
  type LensRequest,
  type LensResult,
  type Moment,
  type Policy,
  type PolicyGrant,
  type Receipt,
  type SearchResult,
  type Source,
  type Status,
  type TimeRange,
  type VerifyResult,
} from "./api"

/* ---------------------------------------------------------------- helpers */

const iso = (d: Date | number) => new Date(d).toISOString().replace(/\.\d{3}Z$/, "Z")
const MIN = 60_000
const HOUR = 60 * MIN

function localAt(dayOffset: number, hms: string): Date {
  const [h, m, s = "0"] = hms.split(":")
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() + dayOffset)
  d.setHours(Number(h), Number(m), Number(s), 0)
  return d
}

function nextLocalMidnight(): Date {
  const d = new Date()
  d.setHours(24, 0, 0, 0)
  return d
}

/** Small deterministic 64-hex digest. Not cryptographic; it only has to make the mock chain verifiable. */
function digest(input: string): string {
  let out = ""
  for (let seed = 1; out.length < 64; seed++) {
    let h1 = 0xdeadbeef ^ seed
    let h2 = 0x41c6ce57 ^ seed
    for (let i = 0; i < input.length; i++) {
      const c = input.charCodeAt(i)
      h1 = Math.imul(h1 ^ c, 2654435761)
      h2 = Math.imul(h2 ^ c, 1597334677)
    }
    h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909)
    h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909)
    out += (h1 >>> 0).toString(16).padStart(8, "0") + (h2 >>> 0).toString(16).padStart(8, "0")
  }
  return out.slice(0, 64)
}

function randomToken(): string {
  const bytes = new Uint8Array(24)
  crypto.getRandomValues(bytes)
  return "mlc_" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")
}

/* ---------------------------------------------------------------- moments */

type Row = [time: string, source: Source, app: string | null, window: string | null, url: string | null, text: string, speaker?: string]

const AX = "accessibility"
const OCR = "ocr"

const CHAT = "#orbit-eng — Slack"
const SO = "https://stackoverflow.com/questions/"
const GH = "https://github.com/orbit/orbit-api"

const TODAY: Row[] = [
  ["08:41:12", "input", "Slack", null, null, "Switched to Slack"],
  ["08:42:05", "screen", "Slack", CHAT, null, "Marco Ruiz: webhooks started failing on staging after last night's deploy. 38 failed deliveries since 02:00"],
  ["08:44:30", "screen", "Slack", CHAT, null, "Priya Shah: could it be the secret rotation? ops rotated the Stripe keys yesterday"],
  ["08:47:02", "input", "Code", null, null, "Switched to Code"],
  ["08:47:40", "screen", "Code", "stripe.py — orbit-api", null, "event = stripe.Webhook.construct_event(payload, sig_header, endpoint_secret)"],
  ["08:52:18", "screen", "Terminal", "zsh — orbit-api", null, "stripe.error.SignatureVerificationError: No signatures found matching the expected signature for payload"],
  ["08:55:51", "screen", "Google Chrome", "Stripe webhook signature fails when body is parsed as JSON - Stack Overflow", SO + "58117423/stripe-webhook-signature-fails", "You need the raw request body. If a JSON body parser runs first, the payload no longer matches the signature header."],
  ["08:58:10", "screen", "Google Chrome", "Check webhook signatures | Stripe Documentation", "https://docs.stripe.com/webhooks/signature", "Stripe signs each webhook event it sends by including a signature in the Stripe-Signature header."],
  ["09:03:44", "screen", "Code", "webhooks/stripe.py — orbit-api", null, "payload = await request.body()  # raw bytes, before any JSON parsing"],
  ["09:06:20", "screen", "Terminal", "zsh — orbit-api", null, "pytest tests/test_webhooks.py -q · 11 passed, 1 failed in 1.92s"],
  ["09:09:05", "screen", "Code", "test_webhooks.py — orbit-api", null, "def test_signature_uses_raw_body(client, signed_payload):"],
  ["09:12:47", "screen", "Terminal", "zsh — orbit-api", null, "pytest tests/test_webhooks.py -q · 12 passed in 1.84s"],
  ["09:15:30", "input", "Terminal", null, null, "Typing in Terminal · 2 min"],
  ["09:18:02", "screen", "Google Chrome", "Use raw request body for webhook signature check · Pull Request #318 · orbit/orbit-api", GH + "/pull/318", "Use raw request body for webhook signature check #318 · 2 files changed · +18 −6. Ping marco.ruiz@orbit.dev for staging logs."],
  ["09:24:40", "screen", "Google Chrome", "Inbox (4) — Gmail", "https://mail.google.com/mail/u/0/#inbox", "Lena Park — Offsite flights are booked, itinerary attached. Reply to lena.park@orbit.dev with dietary needs."],
  ["09:31:15", "screen", "Slack", CHAT, null, "You: fix is up in #318 — the raw body was getting parsed before the signature check"],
  ["09:40:30", "screen", "Zoom", "Sprint planning — Zoom", null, "Sprint planning · 6 participants · Priya Shah is sharing"],
  ["10:00:12", "audio", null, null, null, "Let's not ship the refunds flow until the webhook fix is on staging.", "Priya Shah"],
  ["10:02:40", "audio", null, null, null, "The fix is in review, PR 318. Staging still has the old signing secret, I'll check the env after this.", "You"],
  ["10:05:05", "audio", null, null, null, "Can you send the runbook to marco.ruiz@orbit.dev after the call?", "Marco Ruiz"],
  ["10:09:30", "audio", null, null, null, "Refunds v2 is blocked on webhook reliability, so let's move it to next sprint.", "Dev Patel"],
  ["10:14:10", "audio", null, null, null, "Action items: you own the staging secret rotation, Marco owns the runbook.", "Priya Shah"],
  ["10:15:20", "screen", "Zoom", "Sprint planning — Zoom", null, "Sprint planning · Sprint 48 board · 14 issues"],
  ["10:18:44", "audio", null, null, null, "I'll pair with Dev on the retry queue tomorrow at ten.", "You"],
  ["10:22:05", "audio", null, null, null, "For the on-call handoff my number is 415 555 0142.", "Marco Ruiz"],
  ["10:31:20", "screen", "Code", ".env.staging — orbit-api", null, "STRIPE_WEBHOOK_SECRET=[API_KEY]"],
  ["10:33:02", "screen", "iTerm2", "staging — kubectl", null, "kubectl -n staging set env deploy/orbit-api STRIPE_WEBHOOK_SECRET=[API_KEY]"],
  ["10:36:45", "screen", "iTerm2", "staging — kubectl", null, "deployment \"orbit-api\" successfully rolled out"],
  ["10:41:10", "screen", "Google Chrome", "hmac — Keyed-Hashing for Message Authentication — Python 3.13 documentation", "https://docs.python.org/3/library/hmac.html", "hmac.compare_digest(a, b) — Return a == b using a constant-time comparison."],
  ["10:48:22", "screen", "Slack", "Marco Ruiz — Slack", null, "Marco Ruiz: staging deliveries are green again"],
  ["10:55:00", "input", "Slack", null, null, "Switched to Slack"],
  ["11:05:30", "screen", "Google Chrome", "orbit/private-infra: runbooks/secrets.md · GitHub", "https://github.com/orbit/private-infra/blob/main/runbooks/secrets.md", "Rotate the webhook signing secret in both the dashboard and the staging env, then redeploy."],
  ["11:12:00", "screen", "Code", "retry_queue.py — orbit-api", null, "async def enqueue_retry(event_id: str, attempt: int) -> None:"],
  ["11:20:41", "screen", "Terminal", "zsh — orbit-api", null, "docker compose up -d redis · Container orbit-redis Started"],
  ["11:27:13", "screen", "Code", "retry_queue.py — orbit-api", null, "backoff = min(2 ** attempt, 300)  # seconds"],
  ["11:34:50", "screen", "Google Chrome", "Exponential backoff with jitter in asyncio - Stack Overflow", SO + "46339064/exponential-backoff-jitter-asyncio", "Use random.uniform(0, base * 2 ** attempt) so retries don't all fire at once."],
  ["11:42:05", "screen", "Google Chrome", "Northwind Bank — Account summary", "https://online.northwindbank.com/accounts", "Checking ··4821 · Available balance $3,214.07 · Card [CARD] · Autopay on the 15th"],
  ["11:44:30", "screen", "Google Chrome", "Northwind Bank — Transfers", "https://online.northwindbank.com/transfers", "Scheduled transfer to Savings · $500.00 · Fri 4 Dec"],
  ["12:46:10", "screen", "Notion", "Q1 roadmap draft — Notion", null, "Refunds v2: target Jan 15, depends on webhook reliability work"],
  ["12:52:33", "screen", "Notion", "Q1 roadmap draft — Notion", null, "Open question: do we need idempotency keys for partial refunds?"],
  ["13:05:00", "screen", "Figma", "Checkout redesign — Figma", null, "Refund confirmation · v3 · Comments (4)"],
  ["13:20:19", "screen", "Code", "refunds.py — orbit-api", null, "def create_refund(charge_id: str, amount: int | None = None, idempotency_key: str | None = None):"],
  ["13:28:47", "screen", "Terminal", "zsh — orbit-api", null, "pytest tests/test_refunds.py -q · 8 passed in 0.94s"],
  ["13:35:02", "input", "Code", null, null, "Typing in Code · 6 min"],
  ["13:41:30", "screen", "Google Chrome", "Add idempotency keys to refunds · Pull Request #321 · orbit/orbit-api", GH + "/pull/321", "Add idempotency keys to refunds #321 · Checks passing · 1 approval"],
  ["13:50:00", "screen", "Slack", CHAT, null, "Dev Patel: retry queue design doc is in Notion, comments welcome"],
  ["14:00:30", "screen", "Zoom", "1:1 Priya — Zoom", null, "1:1 Priya · 2 participants"],
  ["14:01:10", "audio", null, null, null, "How's the on-call load been this week?", "Priya Shah"],
  ["14:04:22", "audio", null, null, null, "Mostly the webhook incident. Once 318 merges it should calm down.", "You"],
  ["14:09:40", "audio", null, null, null, "Let's write a short postmortem and share it on Friday.", "Priya Shah"],
  ["14:15:02", "audio", null, null, null, "I'll draft it tomorrow morning.", "You"],
  ["14:40:18", "screen", "Code", "POSTMORTEM.md — orbit-api", null, "## Timeline · 02:00 secret rotated · 08:40 first alert · 10:36 staging fixed"],
  ["14:52:06", "screen", "Terminal", "zsh — orbit-api", null, "git log --oneline -3 · a41c9e2 Use raw body for webhook signature check"],
  ["15:03:30", "screen", "Google Chrome", "Actions · orbit/orbit-api", GH + "/actions", "CI · main · build #1284 passed in 4m 12s"],
  ["15:10:00", "input", "Google Chrome", null, null, "Clicked “Merge pull request”"],
  ["15:12:44", "screen", "Slack", CHAT, null, "You: #318 merged, prod deploy at 4"],
  ["15:25:00", "screen", "Messages", "Messages — Mom", null, "Mom: call me when you're free, it's about Sunday"],
  ["15:40:12", "screen", "Terminal", "zsh — orbit-api", null, "curl -s -X POST localhost:8000/webhooks/stripe → 200 OK"],
  ["15:48:55", "screen", "Code", "stripe.py — orbit-api", null, "logger.info(\"webhook verified\", extra={\"event_id\": event.id})"],
  ["16:02:30", "screen", "iTerm2", "prod — kubectl", null, "kubectl -n prod rollout status deploy/orbit-api · successfully rolled out"],
  ["16:10:05", "screen", "Google Chrome", "Webhooks — Stripe Dashboard", "https://dashboard.stripe.com/webhooks", "Webhook endpoint · 0 failed deliveries in the last hour"],
  ["16:20:00", "input", "Terminal", null, null, "Typing in Terminal · 1 min"],
  ["16:31:40", "screen", "Google Chrome", "How to test Stripe webhooks locally - Stack Overflow", SO + "61047373/test-stripe-webhooks-locally", "Use the Stripe CLI: stripe listen --forward-to localhost:8000/webhooks/stripe"],
  ["16:45:12", "screen", "Code", "retry_queue.py — orbit-api", null, "await redis.zadd(\"webhook:retries\", {event_id: due_at})"],
  ["17:02:00", "screen", "Slack", CHAT, null, "Priya Shah: nice work today. Postmortem Friday 11:00, call 415-555-0199 if the bridge fails."],
  ["17:15:30", "screen", "Google Chrome", "lofi beats to code to — YouTube", "https://www.youtube.com/watch?v=jfKfPfyJRdk", "lofi beats to code to · LIVE"],
  ["17:30:10", "screen", "Terminal", "zsh — orbit-api", null, "pytest -q · 64 passed in 6.31s"],
  ["17:42:00", "screen", "Code", "retry_queue.py — orbit-api", null, "# TODO: dead-letter the event after 8 attempts"],
  ["17:55:20", "input", "Code", null, null, "Typing in Code · 9 min"],
  ["18:08:40", "screen", "Terminal", "zsh — orbit-api", null, "git push origin retry-queue · remote: Create a pull request for 'retry-queue'"],
  ["18:14:05", "screen", "Slack", CHAT, null, "You: retry queue PR tomorrow, signing off"],
]

const YESTERDAY: Row[] = [
  ["09:02:10", "screen", "Slack", CHAT, null, "Dev Patel: who owns the staging Stripe keys rotation tonight?"],
  ["09:10:44", "screen", "Code", "README.md — orbit-api", null, "## Local setup · uv sync · make dev"],
  ["09:25:03", "screen", "Terminal", "zsh — orbit-api", null, "make dev · uvicorn running on http://127.0.0.1:8000"],
  ["09:48:30", "screen", "Google Chrome", "FastAPI — Request body", "https://fastapi.tiangolo.com/tutorial/body/", "When you need to send data from a client to your API, you send it as a request body."],
  ["10:05:00", "audio", null, null, null, "Standup: I'm on the refunds idempotency work today.", "You"],
  ["10:06:12", "audio", null, null, null, "I'll rotate the Stripe secrets tonight after the release.", "Dev Patel"],
  ["10:07:40", "audio", null, null, null, "Remember the offsite RSVP is due Friday.", "Priya Shah"],
  ["10:30:15", "screen", "Code", "refunds.py — orbit-api", null, "class RefundRequest(BaseModel): charge_id: str; amount: int | None"],
  ["11:15:22", "screen", "Google Chrome", "orbit/orbit-api · Issue #301 · Refunds v2 tracking", GH + "/issues/301", "Refunds v2 tracking · 6 of 11 tasks done"],
  ["11:40:00", "input", "Code", null, null, "Typing in Code · 12 min"],
  ["12:30:41", "screen", "Google Chrome", "Northwind Bank — Statements", "https://online.northwindbank.com/statements", "November statement ready · Card [CARD]"],
  ["13:45:09", "screen", "Notion", "Offsite planning — Notion", null, "Offsite: Lisbon, 12–14 Jan. Flights via the travel desk."],
  ["14:20:33", "screen", "Terminal", "zsh — orbit-api", null, "alembic upgrade head · Running upgrade 41b2 -> 7c9e, add refunds.idempotency_key"],
  ["15:02:18", "screen", "Code", "test_refunds.py — orbit-api", null, "def test_refund_is_idempotent(client):"],
  ["15:35:50", "screen", "Google Chrome", "Idempotent requests | Stripe API Reference", "https://docs.stripe.com/api/idempotent_requests", "Stripe's idempotency works by saving the resulting status code and body of the first request."],
  ["16:10:27", "screen", "Slack", CHAT, null, "You: refunds migration is on staging"],
  ["16:50:02", "screen", "Messages", "Messages — Sam", null, "Sam: dinner at 8?"],
  ["17:22:45", "screen", "Terminal", "zsh — orbit-api", null, "git push origin refunds-idempotency"],
  ["17:40:00", "input", "Google Chrome", null, null, "Clicked “Create pull request”"],
]

function buildMoments(): Moment[] {
  const rows: { at: Date; r: Row }[] = [
    ...YESTERDAY.map((r) => ({ at: localAt(-1, r[0]), r })),
    ...TODAY.map((r) => ({ at: localAt(0, r[0]), r })),
  ]
  const now = Date.now()
  return rows
    .filter((x) => x.at.getTime() <= now)
    .sort((a, b) => a.at.getTime() - b.at.getTime())
    .map(({ at, r }, i) => {
      const [, source, app, win, url, text, speaker] = r
      const id = i + 1
      const isOcr = source === "screen" && (app === "Terminal" || app === "iTerm2" || app === "Zoom" || app === "Figma")
      const textSource = source === "audio" ? "transcription" : source === "input" ? "events" : isOcr ? OCR : AX
      const ref = source === "audio" ? `audio:${id}` : source === "input" ? `input:${id}` : isOcr ? `frame:${id}` : `ax:${id}`
      return {
        id,
        ref,
        ts: iso(at),
        source,
        app,
        window: win,
        url,
        domain: url ? new URL(url).hostname.replace(/^www\./, "") : null,
        speaker: speaker ?? null,
        text_source: textSource,
        text,
      }
    })
}

/* ------------------------------------------------------------------ policy */

interface Scope {
  sources: Source[]
  apps: string[]
  sites: string[]
  window_globs: string[]
  lookback_hours: number
  fields: string[]
  max_items: number
  max_chars: number
  masked: string[]
}

const MASK_ALL = ["EMAIL", "PHONE", "API_KEY", "CARD"]
const DENY_WINDOWS = ["*gmail*", "*bank*", "*1password*", "*private*", "*incognito*"]

const GRANTS: Record<string, Record<string, Scope>> = {
  cursor: {
    coding_help: {
      sources: ["screen"],
      apps: ["Code", "Cursor", "Terminal", "iTerm2", "Google Chrome"],
      sites: ["github.com", "stackoverflow.com", "docs.python.org"],
      window_globs: DENY_WINDOWS,
      lookback_hours: 168,
      fields: ["time", "app", "text"],
      max_items: 5,
      max_chars: 1200,
      masked: MASK_ALL,
    },
  },
  claude_desktop: {
    meeting_recap: {
      sources: ["audio"],
      apps: [],
      sites: [],
      window_globs: [],
      lookback_hours: 24,
      fields: ["time", "speaker", "text"],
      max_items: 8,
      max_chars: 2000,
      masked: ["EMAIL", "PHONE"],
    },
  },
}

/** consent_grant templates: what a requestable purpose would be granted if the user approves. */
const TEMPLATES: Record<string, Scope> = {
  coding_help: {
    sources: ["screen"],
    apps: ["Code", "Cursor", "Terminal", "iTerm2"],
    sites: [],
    window_globs: DENY_WINDOWS,
    lookback_hours: 24,
    fields: ["time", "app", "text"],
    max_items: 3,
    max_chars: 800,
    masked: MASK_ALL,
  },
  meeting_recap: {
    sources: ["audio"],
    apps: [],
    sites: [],
    window_globs: [],
    lookback_hours: 24,
    fields: ["time", "speaker", "text"],
    max_items: 5,
    max_chars: 1500,
    masked: ["EMAIL", "PHONE"],
  },
}

const PURPOSES = [
  { id: "coding_help", description: "Help with code, terminals and developer docs", requestable: true },
  { id: "meeting_recap", description: "Summarise recent meetings", requestable: true },
  { id: "writing_help", description: "Help drafting documents and messages", requestable: false },
]

const MASK_WORDS: Record<string, string> = { EMAIL: "emails", PHONE: "phone numbers", API_KEY: "keys", CARD: "card numbers" }

function listWords(xs: string[]): string {
  if (xs.length <= 1) return xs.join("")
  return xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1]
}

function scopeLines(s: Scope): string[] {
  const lines: string[] = []
  const src = s.sources
  if (src.length === 1 && src[0] === "screen") lines.push("Screen text only")
  else if (src.length === 1 && src[0] === "audio") lines.push("Audio transcripts only")
  else lines.push(`Sources: ${src.join(", ")}`)
  if (s.apps.length) lines.push(`Apps: ${[...s.apps].sort().join(", ")}`)
  if (s.sites.length) lines.push(`Sites: ${s.sites.join(", ")}`)
  if (s.window_globs.length) lines.push(`Hides windows matching ${s.window_globs.slice(0, 2).join(", ")}, …`)
  const h = s.lookback_hours
  lines.push(h % 24 === 0 ? (h === 24 ? "Last 24 hours" : `Last ${h / 24} days`) : `Last ${h} hours`)
  lines.push(`Up to ${s.max_items} snippets, ${s.max_chars} characters`)
  lines.push(`Releases ${s.fields.join(", ")}`)
  if (s.masked.length) lines.push(`Masks ${listWords(s.masked.map((m) => MASK_WORDS[m] ?? m.toLowerCase()))}`)
  return lines
}

function policyDoc(): Policy {
  const grants: Record<string, PolicyGrant[]> = {}
  for (const [agent, byPurpose] of Object.entries(GRANTS)) {
    grants[agent] = Object.entries(byPurpose).map(([purpose, s]) => ({
      purpose,
      sources: s.sources,
      apps: s.apps,
      sites: s.sites,
      lookback_hours: s.lookback_hours,
      fields: s.fields,
      max_items: s.max_items,
      max_chars: s.max_chars,
      masked: s.masked,
      scope: scopeLines(s),
    }))
  }
  return {
    version: 1,
    sha256: "3f9a1c2b7d10",
    path: "~/.memorylayer/policy.yaml",
    purposes: PURPOSES,
    grants,
    ingest: {
      redact: ["API_KEY", "CARD"],
      exclude: { apps: ["1Password", "Keychain Access"], window_globs: ["*incognito*", "*private browsing*"], url_domains: [] },
    },
  }
}

/* ------------------------------------------------------------------- state */

interface State {
  moments: Moment[]
  paused: boolean
  pausedUntil: number | null
  agents: Agent[]
  consents: Consent[]
  receipts: Receipt[]
  lastIngest: number
}

const AGENT_NAMES: Record<string, string> = {
  cursor: "Cursor",
  claude_desktop: "Claude Desktop",
  claude_code: "Claude Code",
  zed: "Zed",
}

function buildConsents(): Consent[] {
  const now = Date.now()
  const base = (id: string, client: string, purpose: string): Consent => {
    const p = PURPOSES.find((x) => x.id === purpose)!
    return {
      id,
      client_id: client,
      agent_name: AGENT_NAMES[client] ?? client,
      purpose,
      purpose_description: p.description,
      status: "pending",
      requested_at: iso(now),
      request_expires_at: null,
      requests: 1,
      decided_at: null,
      duration: null,
      expires_at: null,
      uses_left: null,
      scope: scopeLines(TEMPLATES[purpose]),
    }
  }
  return [
    { ...base("c_q8w4", "claude_code", "coding_help"), requested_at: iso(now - 3 * MIN), request_expires_at: iso(now + 27 * MIN), requests: 2 },
    {
      ...base("c_3h8x", "claude_desktop", "coding_help"),
      status: "approved",
      requested_at: iso(localAt(0, "11:50:02")),
      request_expires_at: iso(localAt(0, "12:05:02")),
      decided_at: iso(localAt(0, "11:51:40")),
      duration: "today",
      expires_at: iso(nextLocalMidnight()),
    },
    {
      ...base("c_7k2m", "claude_desktop", "coding_help"),
      status: "used",
      requested_at: iso(localAt(-1, "15:12:00")),
      decided_at: iso(localAt(-1, "15:12:31")),
      duration: "once",
      expires_at: iso(localAt(-1, "16:12:31")),
      uses_left: 0,
    },
    {
      ...base("c_9p4d", "cursor", "meeting_recap"),
      status: "denied",
      requested_at: iso(localAt(-1, "16:20:05")),
      decided_at: iso(localAt(-1, "16:20:40")),
    },
    {
      ...base("c_2f6n", "claude_code", "meeting_recap"),
      status: "expired",
      requested_at: iso(localAt(-1, "11:02:00")),
      request_expires_at: iso(localAt(-1, "11:17:00")),
    },
  ]
}

interface ReceiptSeed {
  at: number
  client: string
  tool?: string
  purpose: string | null
  decision: Receipt["decision"]
  reason: string
  grant?: string | null
  released?: number
  chars?: number
  masked?: Record<string, number>
  withheld?: Record<string, number>
  maxItems?: number
  maxChars?: number
  consent?: string
}

function buildReceipts(moments: Moment[]): Receipt[] {
  const now = Date.now()
  const t = (hms: string) => localAt(0, hms).getTime()
  const seeds: ReceiptSeed[] = [
    { at: t("08:49:10"), client: "cursor", tool: "my_access", purpose: null, decision: "allow", reason: "granted", grant: "policy" },
    { at: t("08:53:02"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 3, chars: 412, withheld: { app_not_allowed: 2 } },
    { at: t("09:07:31"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 5, chars: 1104, masked: { EMAIL: 1 }, withheld: { app_not_allowed: 3, site_not_allowed: 1 } },
    { at: t("10:27:45"), client: "claude_desktop", purpose: "meeting_recap", decision: "allow", reason: "granted", released: 6, chars: 618, masked: { EMAIL: 1, PHONE: 1 }, maxItems: 8, maxChars: 2000 },
    { at: t("10:38:12"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 2, chars: 241, masked: { API_KEY: 1 } },
    { at: t("11:50:02"), client: "claude_desktop", purpose: "coding_help", decision: "pending", reason: "consent_pending", grant: null, consent: "c_3h8x" },
    { at: t("11:52:20"), client: "claude_desktop", purpose: "coding_help", decision: "allow", reason: "granted", grant: "consent:c_3h8x", released: 3, chars: 655, maxItems: 3, maxChars: 800, withheld: { window_denied: 1 } },
    { at: t("12:20:40"), client: "cursor", purpose: "coding_help", decision: "deny", reason: "paused", grant: null },
    { at: t("12:58:03"), client: "claude_desktop", purpose: "writing_help", decision: "deny", reason: "no_grant", grant: null },
    { at: t("13:30:55"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 4, chars: 802, withheld: { app_not_allowed: 2, site_not_allowed: 1 } },
    { at: t("14:20:14"), client: "claude_desktop", purpose: "meeting_recap", decision: "allow", reason: "granted", released: 4, chars: 290, maxItems: 8, maxChars: 2000 },
    { at: t("15:44:09"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 5, chars: 1187, withheld: { window_denied: 1, site_not_allowed: 2 } },
    { at: t("16:55:30"), client: "cursor", purpose: "coding_help", decision: "error", reason: "index_unavailable", grant: null },
    { at: t("17:31:48"), client: "cursor", purpose: "coding_help", decision: "allow", reason: "granted", released: 3, chars: 530 },
    { at: now - 4 * MIN, client: "claude_code", tool: "my_access", purpose: null, decision: "allow", reason: "granted", grant: null },
    { at: now - 3 * MIN, client: "claude_code", purpose: "coding_help", decision: "pending", reason: "consent_pending", grant: null, consent: "c_q8w4" },
    { at: now - 1 * MIN, client: "claude_code", purpose: "coding_help", decision: "pending", reason: "consent_pending", grant: null, consent: "c_q8w4" },
  ]

  const out: Receipt[] = []
  let prev = "0".repeat(64)
  seeds
    .filter((s) => s.at <= now)
    .sort((a, b) => a.at - b.at)
    .forEach((s, i) => {
      const seq = i + 1
      const lookback = s.client === "claude_desktop" && s.purpose === "meeting_recap" ? 24 : 168
      const wantSource = s.purpose === "meeting_recap" ? "audio" : "screen"
      const pool = moments.filter((m) => m.source === wantSource && new Date(m.ts).getTime() <= s.at).slice(-12)
      const released = (s.released ? pool.slice(-s.released) : []).map((m) => ({
        ref: m.ref,
        ts: m.ts,
        chars: Math.max(40, Math.round((s.chars ?? 0) / (s.released || 1))),
      }))
      const withheldCount = Object.values(s.withheld ?? {}).reduce((a, b) => a + b, 0)
      const isSearch = (s.tool ?? "search_memory") === "search_memory"
      const body: Omit<Receipt, "record_hash"> = {
        seq,
        ts: iso(s.at),
        tool: s.tool ?? "search_memory",
        client_id: s.client,
        purpose: s.purpose,
        decision: s.decision,
        reason: s.reason,
        grant: s.grant === undefined ? "policy" : s.grant,
        retrieval: "index",
        scope: s.decision === "allow" && isSearch ? { from: iso(s.at - lookback * HOUR), to: iso(s.at) } : null,
        released,
        masked: s.masked ?? {},
        withheld: { count: withheldCount, by_reason: s.withheld ?? {} },
        budget:
          s.decision === "allow" && isSearch
            ? { items: `${s.released ?? 0}/${s.maxItems ?? 5}`, chars: `${s.chars ?? 0}/${s.maxChars ?? 1200}` }
            : null,
        latency_ms: Math.round((1.2 + ((seq * 37) % 50) / 10) * 10) / 10,
        query_sha256: isSearch ? digest(`q${seq}`) : null,
        policy_version: 1,
        policy_sha256: "3f9a1c2b7d10",
        prev_hash: prev,
        ...(s.consent ? { consent_id: s.consent } : {}),
      }
      const record_hash = digest(prev + JSON.stringify(body))
      out.push({ ...body, record_hash })
      prev = record_hash
    })
  return out
}

function buildAgents(receipts: Receipt[]): Agent[] {
  const last = (id: string) => {
    const r = [...receipts].reverse().find((x) => x.client_id === id)
    return r ? { seq: r.seq, ts: r.ts, decision: r.decision, purpose: r.purpose } : null
  }
  const now = Date.now()
  return [
    {
      id: "cursor",
      name: "Cursor",
      status: "active",
      created_at: iso(now - 6 * 24 * HOUR),
      grants: ["coding_help"],
      temporary: [],
      last_request: last("cursor"),
    },
    {
      id: "claude_desktop",
      name: "Claude Desktop",
      status: "active",
      created_at: iso(now - 4 * 24 * HOUR),
      grants: ["meeting_recap"],
      temporary: [{ consent_id: "c_3h8x", purpose: "coding_help", expires_at: iso(nextLocalMidnight()), uses_left: null }],
      last_request: last("claude_desktop"),
    },
    {
      id: "claude_code",
      name: "Claude Code",
      status: "active",
      created_at: iso(now - 2 * HOUR),
      grants: [],
      temporary: [],
      last_request: last("claude_code"),
    },
    {
      id: "zed",
      name: "Zed",
      status: "revoked",
      created_at: iso(now - 9 * 24 * HOUR),
      grants: [],
      temporary: [],
      last_request: null,
    },
  ]
}

let state: State | null = null

function getState(): State {
  if (!state) {
    const moments = buildMoments()
    const receipts = buildReceipts(moments)
    state = {
      moments,
      paused: false,
      pausedUntil: null,
      agents: buildAgents(receipts),
      consents: buildConsents(),
      receipts,
      lastIngest: Date.now() - 40_000,
    }
  }
  const s = state
  const now = Date.now()
  if (s.paused && s.pausedUntil !== null && s.pausedUntil <= now) {
    s.paused = false
    s.pausedUntil = null
  }
  for (const c of s.consents) {
    if (c.status === "pending" && c.request_expires_at && new Date(c.request_expires_at).getTime() <= now) c.status = "expired"
    if (c.status === "approved" && c.expires_at && new Date(c.expires_at).getTime() <= now) c.status = "expired"
  }
  for (const a of s.agents) {
    a.temporary = a.temporary.filter((t) => {
      const c = s.consents.find((x) => x.id === t.consent_id)
      return c?.status === "approved"
    })
  }
  if (!s.paused && now - s.lastIngest > 60_000) s.lastIngest = now - 5_000
  return s
}

/* ------------------------------------------------------------------ search */

function tokens(q: string): string[] {
  return q
    .toLowerCase()
    .split(/[^\p{L}\p{N}_.#-]+/u)
    .filter((w) => w.length > 1)
}

function matches(m: Moment, words: string[]): boolean {
  if (!words.length) return true
  const hay = [m.text, m.app, m.window, m.domain, m.speaker].filter(Boolean).join(" ").toLowerCase()
  // Loose AND: at least half the query words must appear.
  return words.filter((w) => hay.includes(w)).length >= Math.ceil(words.length / 2)
}

function search(params: URLSearchParams): SearchResult {
  const s = getState()
  const q = params.get("q") ?? ""
  const words = tokens(q)
  const source = params.get("source")
  const app = params.get("app")
  const from = params.get("from")
  const to = params.get("to")
  const limit = Math.min(Number(params.get("limit") ?? 50), 500)
  const offset = Number(params.get("offset") ?? 0)
  const hits = s.moments
    .filter((m) => (!source || m.source === source) && (!app || m.app === app))
    .filter((m) => (!from || m.ts >= from) && (!to || m.ts < to))
    .filter((m) => matches(m, words))
    .sort((a, b) => (a.ts < b.ts ? 1 : -1))
  return { total: hits.length, results: hits.slice(offset, offset + limit) }
}

/* -------------------------------------------------------------------- lens */

function globMatch(glob: string, value: string): boolean {
  const re = new RegExp("^" + glob.split("*").map((p) => p.replace(/[.+?^${}()|[\]\\]/g, "\\$&")).join(".*") + "$", "i")
  return re.test(value)
}

function hiddenReason(m: Moment, sc: Scope, windowFrom: number): HiddenReason | null {
  if (!sc.sources.includes(m.source)) return "source_not_allowed"
  if (new Date(m.ts).getTime() < windowFrom) return "outside_time_window"
  if (m.source !== "audio" && sc.apps.length && (!m.app || !sc.apps.includes(m.app))) return "app_not_allowed"
  if (m.domain && !sc.sites.some((d) => m.domain === d || m.domain!.endsWith("." + d))) return "site_not_allowed"
  const title = [m.window, m.url].filter(Boolean).join(" ")
  if (title && sc.window_globs.some((g) => globMatch(g, title))) return "window_denied"
  return null
}

function maskText(text: string, masked: string[]): string {
  let t = text
  if (masked.includes("EMAIL")) t = t.replace(/[\w.+-]+@[\w-]+\.[\w.-]+/g, "[EMAIL]")
  if (masked.includes("PHONE")) t = t.replace(/\b\d{3}[ .-]\d{3}[ .-]\d{4}\b/g, "[PHONE]")
  return t
}

function rangeStart(tr: TimeRange | null | undefined, now: number): number | null {
  if (!tr) return null
  if (tr === "last_hour") return now - HOUR
  if (tr === "last_24h") return now - 24 * HOUR
  if (tr === "last_7d") return now - 7 * 24 * HOUR
  const d = new Date(now)
  d.setHours(0, 0, 0, 0)
  return d.getTime()
}

function lensFor(
  agentId: string,
  purpose: string,
  opts: { q?: string | null; from?: string; to?: string; time_range?: TimeRange | null; forceTemplate?: boolean },
): LensResult {
  const s = getState()
  const agent = s.agents.find((a) => a.id === agentId)
  if (!agent) return { decision: "deny", reason: "unknown_agent", message: `No agent called "${agentId}" is connected.` }
  if (agent.status !== "active")
    return { decision: "deny", reason: "agent_revoked", message: `${agent.name}'s access was revoked. It can't see anything.` }
  const p = PURPOSES.find((x) => x.id === purpose)
  if (!p) return { decision: "deny", reason: "unknown_purpose", message: `"${purpose}" is not a purpose in your policy.` }

  let scope: Scope | undefined
  let decision: "allow" | "would_ask" = "allow"
  let grantSource: string | null = null
  let reason = "granted"
  const policyGrant = GRANTS[agentId]?.[purpose]
  const temp = agent.temporary.find((t) => t.purpose === purpose)
  if (!opts.forceTemplate && policyGrant) {
    scope = policyGrant
    grantSource = "policy"
  } else if (!opts.forceTemplate && temp && TEMPLATES[purpose]) {
    scope = TEMPLATES[purpose]
    grantSource = `consent:${temp.consent_id}`
  } else if (p.requestable && TEMPLATES[purpose]) {
    scope = TEMPLATES[purpose]
    decision = "would_ask"
    reason = "consent_required"
  }
  if (!scope)
    return {
      decision: "deny",
      reason: "no_grant",
      message: `${agent.name} has no access for ${purpose.replace(/_/g, " ")}, and it can't ask for it.`,
    }

  const now = Date.now()
  const scopeFrom = now - scope.lookback_hours * HOUR
  const viewFrom = opts.from ? new Date(opts.from).getTime() : scopeFrom
  const viewTo = opts.to ? new Date(opts.to).getTime() : now

  const lensMoments: LensMoment[] = []
  const byReason: Partial<Record<HiddenReason, number>> = {}
  let visible = 0
  for (const m of s.moments) {
    const t = new Date(m.ts).getTime()
    if (t < viewFrom || t >= viewTo) continue
    const r = hiddenReason(m, scope, scopeFrom)
    lensMoments.push({ id: m.id, visible: !r, reason: r })
    if (r) byReason[r] = (byReason[r] ?? 0) + 1
    else visible++
  }

  let items: LensItem[] = []
  let note: string | null = null
  const q = (opts.q ?? "").trim()
  if (q) {
    const words = tokens(q)
    const trFrom = rangeStart(opts.time_range, now)
    const from = Math.max(scopeFrom, trFrom ?? scopeFrom)
    const matched = s.moments
      .filter((m) => new Date(m.ts).getTime() >= from && matches(m, words))
      .sort((a, b) => (a.ts < b.ts ? 1 : -1))
    const ok = matched.filter((m) => !hiddenReason(m, scope!, scopeFrom))
    const hiddenHits = matched.length - ok.length
    let budget = scope.max_chars
    for (const m of ok.slice(0, scope.max_items)) {
      if (budget <= 0) break
      let text = maskText(m.text, scope.masked)
      if (text.length > budget) text = text.slice(0, Math.max(0, budget - 1)) + "…"
      budget -= text.length
      const item: LensItem = {}
      for (const f of scope.fields) {
        if (f === "time") item.time = m.ts
        else if (f === "app") item.app = m.app
        else if (f === "text") item.text = text
        else if (f === "speaker") item.speaker = m.speaker
        else if (f === "window") item.window = m.window
        else if (f === "url") item.url = m.url
      }
      items.push(item)
    }
    if (hiddenHits > 0) note = "More moments matched, but they are outside your access for this purpose."
    else if (ok.length > items.length) note = "More moments matched than this request's budget allows."
    if (!ok.length && !hiddenHits) items = []
  }

  return {
    decision,
    reason,
    grant_source: grantSource,
    scope: {
      lines: scopeLines(scope),
      from: iso(scopeFrom),
      to: iso(now),
      fields: scope.fields,
      max_items: scope.max_items,
      max_chars: scope.max_chars,
      masked: scope.masked,
    },
    items,
    note,
    counts: { visible, hidden: lensMoments.length - visible, hidden_by_reason: byReason },
    moments: lensMoments,
  }
}

/* ----------------------------------------------------------------- handlers */

function status(): Status {
  const s = getState()
  const by: Partial<Record<Source, number>> = {}
  for (const m of s.moments) by[m.source] = (by[m.source] ?? 0) + 1
  const jitter = (base: number, spread: number) => Math.round((base + Math.random() * spread) * 100) / 100
  return {
    paused: s.paused,
    paused_until: s.pausedUntil ? iso(s.pausedUntil) : null,
    retrieval: "index",
    policy: { version: 1, sha256: "3f9a1c2b7d10" },
    index: {
      moments: s.moments.length,
      by_source: by,
      first: s.moments[0]?.ts ?? null,
      last: s.moments[s.moments.length - 1]?.ts ?? null,
      last_ingest: iso(s.lastIngest),
      excluded_total: 3,
    },
    capture: { ok: true, url: "http://127.0.0.1:3030", error: null },
    consent_pending: s.consents.filter((c) => c.status === "pending").length,
    agents: s.agents.filter((a) => a.status === "active").length,
    receipts: s.receipts.length,
    resources: {
      memoryd: { cpu_pct: jitter(0.3, 0.4), cpu_pct_machine: jitter(0.03, 0.05), rss_mb: jitter(61, 2) },
      capture: { cpu_pct: jitter(6.5, 3), cpu_pct_machine: jitter(0.8, 0.4), rss_mb: jitter(405, 12) },
    },
  }
}

function approve(c: Consent, duration: ConsentDuration) {
  const s = getState()
  const now = Date.now()
  c.status = "approved"
  c.decided_at = iso(now)
  c.duration = duration
  c.uses_left = duration === "once" ? 1 : null
  c.expires_at = iso(
    duration === "once" || duration === "1h" ? now + HOUR : duration === "today" ? nextLocalMidnight().getTime() : now + 7 * 24 * HOUR,
  )
  const agent = s.agents.find((a) => a.id === c.client_id)
  if (agent) {
    agent.temporary = agent.temporary.filter((t) => t.purpose !== c.purpose)
    agent.temporary.push({ consent_id: c.id, purpose: c.purpose, expires_at: c.expires_at, uses_left: c.uses_left })
  }
}

function connectSnippets(token: string) {
  const url = "http://127.0.0.1:7341/mcp"
  return {
    claude_code: `claude mcp add --transport http memory-layer ${url} --header "Authorization: Bearer ${token}"`,
    cursor: { mcpServers: { "memory-layer": { url, headers: { Authorization: `Bearer ${token}` } } } },
    claude_desktop: {
      mcpServers: {
        "memory-layer": {
          command: "uvx",
          args: ["mcp-proxy", "--transport", "streamablehttp", url],
          env: { API_ACCESS_TOKEN: token },
        },
      },
    },
  }
}

function verify(receipts: Receipt[]): VerifyResult {
  let prev = "0".repeat(64)
  for (const r of receipts) {
    const { record_hash, ...body } = r
    if (r.prev_hash !== prev || digest(prev + JSON.stringify(body)) !== record_hash) {
      return { ok: false, count: receipts.length, first_bad_seq: r.seq, detail: `record_hash mismatch at seq ${r.seq}`, head: null }
    }
    prev = record_hash
  }
  return { ok: true, count: receipts.length, first_bad_seq: null, detail: "", head: receipts.at(-1)?.record_hash ?? null }
}

function bad(status: number, msg: string): never {
  const kind = status === 404 ? "not_found" : status === 401 ? "unauthorized" : "bad_request"
  throw new ApiError(status, kind, msg)
}

function route(method: string, path: string, body: unknown): unknown {
  const s = getState()
  const url = new URL(path, "http://mock.local")
  const p = url.pathname
  const params = url.searchParams
  const b = (body ?? {}) as Record<string, unknown>
  let m: RegExpMatchArray | null

  if (method === "GET" && p === "/health") return { ok: true }
  if (method === "GET" && p === "/v1/status") return status()

  if (method === "POST" && p === "/v1/pause") {
    const minutes = b.minutes
    if (minutes !== null && (typeof minutes !== "number" || minutes <= 0)) bad(400, "minutes must be a positive number or null")
    s.paused = true
    s.pausedUntil = typeof minutes === "number" ? Date.now() + minutes * MIN : null
    return { paused: true, paused_until: s.pausedUntil ? iso(s.pausedUntil) : null }
  }
  if (method === "POST" && p === "/v1/resume") {
    s.paused = false
    s.pausedUntil = null
    return { paused: false, paused_until: null }
  }
  if (method === "POST" && p === "/v1/forget") {
    const minutes = b.last_minutes
    if (typeof minutes !== "number" || minutes < 1) bad(400, "last_minutes must be a whole number from 1 to 10080")
    const to = Date.now()
    const from = to - (minutes as number) * MIN
    return { from: iso(from), to: iso(to), index: { moments: 0, by_source: {} }, capture: {}, capture_error: null, receipt_id: 0 }
  }
  if (method === "POST" && p === "/v1/ingest") {
    s.lastIngest = Date.now()
    return { fetched: 0, added: 0, duplicates: 0, excluded: 0, masked: {}, purged: 0, errors: [], seconds: 0.02 }
  }

  if (method === "GET" && p === "/v1/agents") return { agents: s.agents }
  if (method === "POST" && p === "/v1/agents") {
    const id = String(b.id ?? "").trim()
    const name = String(b.name ?? "").trim() || id
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id)) bad(400, "id must be lowercase letters, digits, _ or -")
    const token = randomToken()
    let agent = s.agents.find((a) => a.id === id)
    if (agent) {
      agent.name = name
      agent.status = "active"
    } else {
      agent = {
        id,
        name,
        status: "active",
        created_at: iso(Date.now()),
        grants: Object.keys(GRANTS[id] ?? {}),
        temporary: [],
        last_request: null,
      }
      s.agents.push(agent)
    }
    AGENT_NAMES[id] = name
    const res: ConnectResult = { id, name, token, snippets: connectSnippets(token) }
    return res
  }
  if (method === "DELETE" && (m = p.match(/^\/v1\/agents\/([^/]+)$/))) {
    const agent = s.agents.find((a) => a.id === decodeURIComponent(m![1]))
    if (!agent) bad(404, "unknown agent")
    agent.status = "revoked"
    agent.temporary = []
    for (const c of s.consents)
      if (c.client_id === agent.id && (c.status === "approved" || c.status === "pending")) c.status = "revoked"
    return { revoked: true }
  }

  if (method === "GET" && p === "/v1/policy") return policyDoc()

  if (method === "GET" && p === "/v1/receipts/verify") return verify(s.receipts)
  if (method === "GET" && p === "/v1/receipts") {
    const limit = Number(params.get("limit") ?? 100)
    const agent = params.get("agent")
    const decision = params.get("decision")
    const list = [...s.receipts]
      .reverse()
      .filter((r) => (!agent || r.client_id === agent) && (!decision || r.decision === decision))
      .slice(0, limit)
    return { receipts: list }
  }

  if (method === "GET" && p === "/v1/consent") {
    const st = params.get("status") ?? "pending"
    const list = s.consents
      .filter((c) => st === "all" || c.status === st)
      .sort((a, b) => (a.requested_at < b.requested_at ? 1 : -1))
    return { consent: list }
  }
  if ((m = p.match(/^\/v1\/consent\/([^/]+)\/(approve|deny|revoke|preview)$/))) {
    const c = s.consents.find((x) => x.id === decodeURIComponent(m![1]))
    if (!c) bad(404, "unknown consent")
    const action = m[2]
    if (action === "preview" && method === "GET") {
      return lensFor(c.client_id, c.purpose, { q: params.get("q"), forceTemplate: true })
    }
    if (method !== "POST") bad(400, "method not allowed")
    if (action === "approve") {
      const d = b.duration
      if (d !== "once" && d !== "1h" && d !== "today" && d !== "7d") bad(400, "duration must be once, 1h, today or 7d")
      if (c.status !== "pending") bad(400, `consent is ${c.status}`)
      approve(c, d)
      return c
    }
    if (action === "deny") {
      if (c.status !== "pending") bad(400, `consent is ${c.status}`)
      c.status = "denied"
      c.decided_at = iso(Date.now())
      return c
    }
    if (action === "revoke") {
      if (c.status !== "approved") bad(400, `consent is ${c.status}`)
      c.status = "revoked"
      const agent = s.agents.find((a) => a.id === c.client_id)
      if (agent) agent.temporary = agent.temporary.filter((t) => t.consent_id !== c.id)
      return c
    }
  }

  if (method === "GET" && p === "/v1/search") return search(params)
  if (method === "POST" && p === "/v1/lens") {
    const r = b as unknown as LensRequest
    if (!r.agent || !r.purpose) bad(400, "agent and purpose are required")
    return lensFor(r.agent, r.purpose, { q: r.q, from: r.from, to: r.to, time_range: r.time_range })
  }

  bad(404, `no route for ${method} ${p}`)
}

export async function mockRequest(method: string, path: string, body?: unknown): Promise<unknown> {
  await new Promise((r) => setTimeout(r, 60 + Math.random() * 120))
  return structuredClone(route(method, path, body))
}
