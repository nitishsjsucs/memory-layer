// The owner's own memory: search and the "see as an agent" lens.
import { qs, request } from "./transport"

export type Source = "screen" | "audio" | "input"
export type TimeRange = "last_hour" | "today" | "last_24h" | "last_7d"
export type HiddenReason =
  | "excluded"
  | "source_not_allowed"
  | "outside_time_window"
  | "app_not_allowed"
  | "site_not_allowed"
  | "window_denied"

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

/** Query parameters, named as memoryd names them. */
export interface SearchParams {
  q?: string
  source?: Source
  app?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

/** Request body, named as memoryd names it. */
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

/** Where a reference is in memory now (a merged ref resolves to the moment it was merged into). */
export interface ResolvedRef {
  id: number
  ref: string
  ts: string
}

export const memoryApi = {
  /** Refs memory no longer holds (forgotten, excluded, expired) are missing from the answer. */
  resolveRefs: (refs: string[]) =>
    request<{ moments: Record<string, ResolvedRef> }>("GET", `/v1/moments${qs({ refs: refs.join(",") })}`),
  search: (p: SearchParams = {}) =>
    request<SearchResult>(
      "GET",
      `/v1/search${qs({ q: p.q, source: p.source, app: p.app, from: p.from, to: p.to, limit: p.limit, offset: p.offset })}`,
    ),
  lens: (body: LensRequest) => request<LensResult>("POST", "/v1/lens", body),
}

export function isLensVisible(r: LensResult | null | undefined): r is LensVisible {
  return !!r && r.decision !== "deny"
}

const PAGE = 200
/** The most moments the timeline loads for one window. */
export const WINDOW_CAP = 3000

/** Pages through /v1/search until `total` is reached (or `cap` moments), for the timeline. Newest first. */
export async function searchAll(p: Omit<SearchParams, "limit" | "offset">, cap = WINDOW_CAP): Promise<SearchResult> {
  const out: Moment[] = []
  const seen = new Set<number>()
  let total = 0
  for (let offset = 0; offset < cap; offset += PAGE) {
    const r = await memoryApi.search({ ...p, limit: PAGE, offset })
    total = r.total
    // New moments can arrive between pages and shift the offsets; never list one twice.
    for (const m of r.results) {
      if (seen.has(m.id)) continue
      seen.add(m.id)
      out.push(m)
    }
    if (r.results.length < PAGE || out.length >= total) break
  }
  return { total, results: out.slice(0, cap) }
}

/** How far back a merge can reach into an existing moment (memoryd/index.py MERGE_SPAN_US). */
const MERGE_SPAN_MS = 10 * 60_000

/**
 * Brings an already loaded window up to date with one request instead of paging through all of it again.
 *
 * Reads the newest page of the window, keeps the older moments already held, and checks the counts against memoryd's
 * total. Anything the counts cannot explain (a Forget, a purge, a compaction, more new moments than one page) falls
 * back to a full read, so the answer is always what a full read would return.
 */
export async function refreshWindow(p: { from: string; to: string }, held: SearchResult): Promise<SearchResult> {
  if (!held.results.length) return searchAll(p)
  const page = await memoryApi.search({ ...p, limit: PAGE, offset: 0 })
  if (page.results.length < PAGE) return page.total === page.results.length ? page : searchAll(p)
  const oldestFresh = page.results.reduce((t, m) => (m.ts < t ? m.ts : t), page.results[0].ts)
  const newestHeld = held.results.reduce((t, m) => (m.ts > t ? m.ts : t), held.results[0].ts)
  // Merges rewrite moments up to ten minutes back; the fresh page must reach past that.
  if (new Date(oldestFresh).getTime() > new Date(newestHeld).getTime() - MERGE_SPAN_MS) return searchAll(p)
  const heldIds = new Set(held.results.map((m) => m.id))
  const freshIds = new Set(page.results.map((m) => m.id))
  const added = page.results.filter((m) => !heldIds.has(m.id)).length
  // Everything newer than the page's oldest moment is in the page, so a held one missing from it was deleted.
  const removed = held.results.filter((m) => m.ts > oldestFresh && !freshIds.has(m.id)).length
  if (page.total !== held.total + added - removed) return searchAll(p)
  const older = held.results.filter((m) => m.ts <= oldestFresh && !freshIds.has(m.id))
  return { total: page.total, results: [...page.results, ...older].slice(0, WINDOW_CAP) }
}
