// Typed client for the memoryd control API (docs/control-api.md).
//
// Three transports, picked once at start-up:
// - mock:    `?mock=1` in the URL (or in the hash). Everything is answered in-process by ./mock.ts.
// - tauri:   invoke("console_auth") -> {base, token}; we call base + path with the bearer header.
// - browser: same-origin `/v1/...`; the Vite dev/preview proxy adds the bearer header.

import { isTauri, tauriInvoke } from "./tauri"

/* ------------------------------------------------------------------ types */

export type Source = "screen" | "audio" | "input"
export type Decision = "allow" | "deny" | "pending" | "error"
export type ConsentStatus = "pending" | "approved" | "denied" | "expired" | "revoked" | "used"
export type ConsentDuration = "once" | "1h" | "today" | "7d"
export type TimeRange = "last_hour" | "today" | "last_24h" | "last_7d"
export type HiddenReason =
  | "excluded"
  | "source_not_allowed"
  | "outside_time_window"
  | "app_not_allowed"
  | "site_not_allowed"
  | "window_denied"

export interface ProcessResources {
  cpu_pct: number
  cpu_pct_machine: number
  rss_mb: number
}

export interface Status {
  paused: boolean
  paused_until: string | null
  retrieval: string
  policy: { version: number; sha256: string }
  index: {
    moments: number
    by_source: Partial<Record<Source, number>>
    first: string | null
    last: string | null
    last_ingest: string | null
    excluded_total: number
  }
  capture: { ok: boolean; url: string; error: string | null }
  consent_pending: number
  agents: number
  receipts: number
  resources: { memoryd: ProcessResources | null; capture: ProcessResources | null }
}

export interface PauseState {
  paused: boolean
  paused_until: string | null
}

export interface IngestResult {
  fetched: number
  added: number
  duplicates: number
  excluded: number
  masked: Record<string, number>
  purged: number
  errors: string[]
  seconds: number
}

export interface TemporaryGrant {
  consent_id: string
  purpose: string
  expires_at: string | null
  uses_left: number | null
}

export interface LastRequest {
  seq: number
  ts: string
  decision: Decision
  purpose: string | null
  tool?: string
}

export interface Agent {
  id: string
  name: string
  status: string // "active" | "revoked"
  created_at: string
  grants: string[]
  temporary: TemporaryGrant[]
  last_request: LastRequest | null
}

export interface ConnectResult {
  id: string
  name: string
  token: string
  snippets: {
    claude_code: string
    cursor: unknown
    claude_desktop: unknown
  }
}

export interface Purpose {
  id: string
  description: string
  requestable: boolean
  /** Scope lines of the consent template (memoryd sends this; not in the contract text). */
  consent_scope?: string[] | null
}

export interface PolicyGrant {
  purpose: string
  description?: string
  sources: Source[]
  /** memoryd sends the string "any" when the grant has no app/site list. */
  apps: string[] | "any"
  sites: string[] | "any"
  lookback_hours: number
  fields: string[]
  max_items: number
  max_chars: number
  masked: string[]
  scope: string[]
}

export interface Policy {
  version: number
  sha256: string
  path: string
  purposes: Purpose[]
  grants: Record<string, PolicyGrant[]>
  ingest: {
    redact: string[]
    exclude: { apps: string[]; window_globs: string[]; url_domains: string[] }
  }
}

/** A receipt after normalisation: memoryd omits the fields that don't apply (deny, pending, my_access). */
export interface Receipt {
  seq: number
  ts: string
  tool: string
  client_id: string
  purpose: string | null
  decision: Decision
  reason: string
  grant: string | null // "policy" | "consent:<id>"
  retrieval: string | null
  scope: { from: string | null; to: string | null } | null
  released: { ref: string; ts: string; chars: number }[]
  masked: Record<string, number>
  withheld: { count: number; by_reason: Record<string, number> }
  budget: { items: string; chars: string } | null
  latency_ms: number
  query_sha256: string | null
  policy_version: number | null
  policy_sha256: string | null
  prev_hash: string
  record_hash: string
  consent_id?: string
}

export interface VerifyResult {
  ok: boolean
  count: number
  first_bad_seq: number | null
  detail: string
  head: string | null
}

export interface ForgetResult {
  from: string
  to: string
  index: { moments: number; by_source: Partial<Record<Source, number>> }
  capture: Record<string, number> | null
  capture_error: string | null
  receipt_id: number
}

export interface Consent {
  id: string
  client_id: string
  agent_name: string
  purpose: string
  purpose_description: string
  status: ConsentStatus
  requested_at: string
  request_expires_at: string | null
  requests: number
  decided_at: string | null
  duration: ConsentDuration | null
  expires_at: string | null
  uses_left: number | null
  scope: string[]
  /** The agent's own one-line reason (untrusted text, shown as a quote). */
  reason?: string | null
}

export interface Moment {
  id: number
  ref: string
  ts: string
  source: Source
  app: string | null
  window: string | null
  url: string | null
  domain: string | null
  speaker: string | null
  text_source: string | null
  text: string
}

export interface SearchResult {
  total: number
  results: Moment[]
}

export interface SearchParams {
  q?: string
  source?: Source
  app?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

export interface LensRequest {
  agent: string
  purpose: string
  q?: string | null
  time_range?: TimeRange | null
  from?: string
  to?: string
}

/** What the agent would receive. Keys are the grant's `fields` (time, app, text, speaker, window, url...). */
export type LensItem = Record<string, string | number | null>

export interface LensScope {
  lines: string[]
  from: string
  to: string
  fields: string[]
  max_items: number
  max_chars: number
  masked: string[]
}

export interface LensMoment {
  id: number
  visible: boolean
  reason: HiddenReason | null
}

export interface LensVisible {
  decision: "allow" | "would_ask"
  reason: string
  grant_source: string | null
  scope: LensScope
  items: LensItem[]
  note: string | null
  counts: { visible: number; hidden: number; hidden_by_reason: Partial<Record<HiddenReason, number>> }
  moments: LensMoment[]
}

export interface LensDenied {
  decision: "deny"
  reason: string
  message: string
}

export type LensResult = LensVisible | LensDenied

export interface Health {
  ok?: boolean
  [k: string]: unknown
}

/* ------------------------------------------------------------- transport */

export type ErrorKind = "unreachable" | "unauthorized" | "not_found" | "bad_request" | "server"

export class ApiError extends Error {
  status: number
  kind: ErrorKind
  /** Dev proxy only: the token file did not exist when the request was proxied. */
  tokenMissing: boolean

  constructor(status: number, kind: ErrorKind, message: string, tokenMissing = false) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.kind = kind
    this.tokenMissing = tokenMissing
  }
}

function detectMock(): boolean {
  if (typeof window === "undefined") return false
  const fromSearch = new URLSearchParams(window.location.search).get("mock")
  const hashQuery = window.location.hash.split("?")[1] ?? ""
  const fromHash = new URLSearchParams(hashQuery).get("mock")
  const v = fromSearch ?? fromHash
  return v === "1" || v === "true"
}

/** Decided once at load so hash navigation can't flip it mid-session. */
export const MOCK = detectMock()

export type TransportKind = "mock" | "tauri" | "browser"
export const TRANSPORT: TransportKind = MOCK ? "mock" : isTauri() ? "tauri" : "browser"

interface ConsoleAuth {
  base: string
  token: string
}

let authPromise: Promise<ConsoleAuth> | null = null

function tauriAuth(): Promise<ConsoleAuth> {
  if (!authPromise) {
    authPromise = tauriInvoke<ConsoleAuth>("console_auth").catch((e: unknown) => {
      authPromise = null
      throw new ApiError(401, "unauthorized", `Could not read the console token: ${String(e)}`, true)
    })
  }
  return authPromise
}

function kindFor(status: number): ErrorKind {
  if (status === 401 || status === 403) return "unauthorized"
  if (status === 404) return "not_found"
  if (status >= 400 && status < 500) return "bad_request"
  return "server"
}

async function httpRequest<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  let url = path
  const headers: Record<string, string> = { Accept: "application/json" }
  if (body !== undefined) headers["Content-Type"] = "application/json"

  if (TRANSPORT === "tauri") {
    const auth = await tauriAuth()
    url = auth.base.replace(/\/$/, "") + path
    headers.Authorization = `Bearer ${auth.token}`
  }

  let res: Response
  try {
    res = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    })
  } catch {
    // memoryd restarts rewrite the token; drop the cached copy so the next call re-reads it.
    authPromise = null
    const where = TRANSPORT === "tauri" ? ` at ${url.slice(0, url.length - path.length)}` : ""
    throw new ApiError(0, "unreachable", `memoryd is not reachable${where}`)
  }

  if (res.status === 401 && TRANSPORT === "tauri" && !retried) {
    authPromise = null
    return httpRequest<T>(method, path, body, true)
  }

  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }

  if (!res.ok) {
    const proxyUnreachable = res.headers.get("x-memorylayer-unreachable") === "1"
    // Vite's own proxy fallback answers 502/504 text/plain when the target refuses the connection.
    if (proxyUnreachable || ((res.status === 502 || res.status === 504) && data === null)) {
      const msg = data && typeof data === "object" && "error" in data ? String((data as { error: unknown }).error) : null
      throw new ApiError(res.status, "unreachable", msg ?? "memoryd is not reachable")
    }
    const msg =
      data && typeof data === "object" && "error" in data ? String((data as { error: unknown }).error) : `HTTP ${res.status}`
    throw new ApiError(res.status, kindFor(res.status), msg, res.headers.get("x-memorylayer-token") === "missing")
  }
  return data as T
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  if (TRANSPORT === "mock") {
    const { mockRequest } = await import("./mock")
    return mockRequest(method, path, body) as Promise<T>
  }
  return httpRequest<T>(method, path, body)
}

function qs(params: Record<string, string | number | null | undefined>): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue
    sp.set(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ""
}

const enc = encodeURIComponent

/* ----------------------------------------------------------- normalising */

// memoryd leaves out fields that don't apply (a denied receipt has no budget, masked or withheld).
// Fill them in once here so views can rely on the shapes in this file.
function normReceipt(r: Partial<Receipt> & Pick<Receipt, "seq" | "ts" | "client_id" | "decision">): Receipt {
  return {
    tool: "search_memory",
    purpose: null,
    reason: "",
    grant: null,
    retrieval: null,
    scope: null,
    budget: null,
    latency_ms: 0,
    query_sha256: null,
    policy_version: null,
    policy_sha256: null,
    prev_hash: "",
    record_hash: "",
    ...r,
    released: r.released ?? [],
    masked: r.masked ?? {},
    withheld: { count: r.withheld?.count ?? 0, by_reason: r.withheld?.by_reason ?? {} },
  }
}

function normAgent(a: Agent): Agent {
  return { ...a, grants: a.grants ?? [], temporary: a.temporary ?? [], last_request: a.last_request ?? null }
}

function normConsent(c: Consent): Consent {
  return { ...c, scope: c.scope ?? [], requests: c.requests ?? 1 }
}

/* ------------------------------------------------------------- endpoints */

export const api = {
  health: () => request<Health>("GET", "/health"),

  status: () => request<Status>("GET", "/v1/status"),
  pause: (minutes: number | null) => request<PauseState>("POST", "/v1/pause", { minutes }),
  resume: () => request<PauseState>("POST", "/v1/resume"),
  forget: (lastMinutes: number) => request<ForgetResult>("POST", "/v1/forget", { last_minutes: lastMinutes }),
  ingest: () => request<IngestResult>("POST", "/v1/ingest"),

  agents: () =>
    request<{ agents: Agent[] }>("GET", "/v1/agents").then((d) => ({ agents: (d.agents ?? []).map(normAgent) })),
  connectAgent: (id: string, name: string) => request<ConnectResult>("POST", "/v1/agents", { id, name }),
  revokeAgent: (id: string) => request<{ revoked: boolean }>("DELETE", `/v1/agents/${enc(id)}`),

  policy: () => request<Policy>("GET", "/v1/policy"),

  receipts: (p: { limit?: number; agent?: string; decision?: Decision } = {}) =>
    request<{ receipts: Receipt[] }>(
      "GET",
      `/v1/receipts${qs({ limit: p.limit ?? 100, agent: p.agent, decision: p.decision })}`,
    ).then((d) => ({ receipts: (d.receipts ?? []).map(normReceipt) })),
  verifyReceipts: () => request<VerifyResult>("GET", "/v1/receipts/verify"),

  consent: (status: "pending" | "all" = "pending") =>
    request<{ consent: Consent[] }>("GET", `/v1/consent${qs({ status })}`).then((d) => ({
      consent: (d.consent ?? []).map(normConsent),
    })),
  approveConsent: (id: string, duration: ConsentDuration) =>
    request<Consent>("POST", `/v1/consent/${enc(id)}/approve`, { duration }),
  denyConsent: (id: string) => request<Consent>("POST", `/v1/consent/${enc(id)}/deny`),
  revokeConsent: (id: string) => request<Consent>("POST", `/v1/consent/${enc(id)}/revoke`),
  previewConsent: (id: string, q?: string) =>
    request<LensResult>("GET", `/v1/consent/${enc(id)}/preview${qs({ q })}`),

  search: (p: SearchParams = {}) =>
    request<SearchResult>(
      "GET",
      `/v1/search${qs({ q: p.q, source: p.source, app: p.app, from: p.from, to: p.to, limit: p.limit, offset: p.offset })}`,
    ),
  lens: (body: LensRequest) => request<LensResult>("POST", "/v1/lens", body),
}

/** Pages through /v1/search until `total` is reached (or `cap` moments), for the timeline. */
export async function searchAll(p: Omit<SearchParams, "limit" | "offset">, cap = 3000): Promise<SearchResult> {
  const page = 200
  const out: Moment[] = []
  let total = 0
  for (let offset = 0; offset < cap; offset += page) {
    const r = await api.search({ ...p, limit: page, offset })
    total = r.total
    out.push(...r.results)
    if (r.results.length < page || out.length >= total) break
  }
  return { total, results: out }
}

export function isLensVisible(r: LensResult | null | undefined): r is LensVisible {
  return !!r && r.decision !== "deny"
}
