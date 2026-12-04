import type { Consent, Decision, HiddenReason, Source } from "./api"

const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", hour12: false })
const timeSecFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false })
const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "short" })
const dateTimeFmt = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  day: "numeric",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
})

export const toDate = (s: string | number | Date) => (s instanceof Date ? s : new Date(s))

export function fmtTime(s: string | number | Date | null | undefined, seconds = false): string {
  if (s === null || s === undefined) return "—"
  return (seconds ? timeSecFmt : timeFmt).format(toDate(s))
}

export function startOfDay(d: Date): Date {
  const x = new Date(d)
  x.setHours(0, 0, 0, 0)
  return x
}

export function addDays(d: Date, n: number): Date {
  const x = new Date(d)
  x.setDate(x.getDate() + n)
  return x
}

export function isSameDay(a: Date, b: Date): boolean {
  return startOfDay(a).getTime() === startOfDay(b).getTime()
}

/** A local calendar day as YYYY-MM-DD (the form memoryd's `day` parameters and the console's URLs use). */
export function dayKey(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** The local midnight of a YYYY-MM-DD day, or null if it isn't one. */
export function parseDayKey(s: string | null | undefined): Date | null {
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return null
  const [y, m, d] = s.split("-").map(Number)
  const x = new Date(y, m - 1, d)
  return Number.isNaN(x.getTime()) || dayKey(x) !== s ? null : x
}

/** UTC ISO 8601 to the second, as memoryd writes times ("2026-12-02T17:12:04Z"). */
export function isoSeconds(d: Date): string {
  return d.toISOString().replace(/\.\d{3}Z$/, "Z")
}

export function fmtDay(d: Date): string {
  const today = startOfDay(new Date())
  const diff = Math.round((startOfDay(d).getTime() - today.getTime()) / 86_400_000)
  const label = dayFmt.format(d)
  if (diff === 0) return `Today · ${label}`
  if (diff === -1) return `Yesterday · ${label}`
  return label
}

/** "14:05" for today, "Tue 1 Dec, 14:05" otherwise. */
export function fmtWhen(s: string | null | undefined): string {
  if (!s) return "—"
  const d = toDate(s)
  return isSameDay(d, new Date()) ? timeFmt.format(d) : dateTimeFmt.format(d)
}

/** Like fmtWhen, but says "today" so a bare time is never ambiguous in a range. */
export function fmtWhenDay(s: string | null | undefined): string {
  if (!s) return "—"
  const d = toDate(s)
  return isSameDay(d, new Date()) ? `today ${timeFmt.format(d)}` : dateTimeFmt.format(d)
}

export function fmtAgo(s: string | null | undefined, now = Date.now()): string {
  if (!s) return "never"
  const sec = Math.round((now - toDate(s).getTime()) / 1000)
  // `now` often comes from a clock that ticks every 30 s, so a time a few seconds ahead of it is the present, not the future
  if (sec < -60) return fmtIn(s, now)
  if (sec < 45) return "just now"
  const min = Math.round(sec / 60)
  if (min < 60) return `${min} min ago`
  const h = Math.round(min / 60)
  if (h < 24) return `${h} h ago`
  const d = Math.round(h / 24)
  return `${d} d ago`
}

export function fmtIn(s: string | null | undefined, now = Date.now()): string {
  if (!s) return "—"
  const sec = Math.round((toDate(s).getTime() - now) / 1000)
  if (sec <= 0) return "now"
  if (sec < 60) return `in ${sec} s`
  const min = Math.round(sec / 60)
  if (min < 60) return `in ${min} min`
  const h = Math.floor(min / 60)
  const rem = min % 60
  if (h < 24) return rem ? `in ${h} h ${rem} min` : `in ${h} h`
  return `in ${Math.round(h / 24)} d`
}

export function fmtNumber(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—"
  return n.toLocaleString()
}

export function humanize(id: string | null | undefined): string {
  if (!id) return "—"
  const s = id.replace(/[_-]+/g, " ").trim()
  return s.charAt(0).toUpperCase() + s.slice(1)
}

export function purposeLabel(id: string | null | undefined): string {
  return humanize(id)
}

export const SOURCE_LABEL: Record<Source, string> = {
  screen: "Screen",
  audio: "Audio",
  input: "Input",
}

export const REASON_LABEL: Record<HiddenReason, string> = {
  excluded: "Excluded",
  source_not_allowed: "Source not allowed",
  outside_time_window: "Outside time window",
  app_not_allowed: "App not allowed",
  site_not_allowed: "Site not allowed",
  window_denied: "Window hidden by rule",
}

export function reasonLabel(r: string | null | undefined): string {
  if (!r) return ""
  return (REASON_LABEL as Record<string, string>)[r] ?? humanize(r)
}

export const DECISION_LABEL: Record<Decision, string> = {
  allow: "Allowed",
  deny: "Denied",
  pending: "Asked you",
  error: "Error",
}

export const CONSENT_STATUS_LABEL: Record<Consent["status"], string> = {
  pending: "Waiting",
  approved: "Approved",
  denied: "Denied",
  expired: "Expired",
  revoked: "Revoked",
  used: "Used",
}

export const DURATION_LABEL: Record<string, string> = {
  once: "Once",
  "1h": "1 hour",
  today: "Today",
  "7d": "7 days",
  automation: "Until you delete the automation", // Automate my work: an approved automation's standing grant
}

export function grantLabel(grant: string | null | undefined): string {
  if (!grant) return "—"
  if (grant === "policy") return "Standing grant (policy)"
  if (grant.startsWith("consent:")) return `Your consent ${grant.slice(8)}`
  return grant
}

export function shortHash(h: string | null | undefined, n = 10): string {
  if (!h) return "—"
  return h.length > n ? `${h.slice(0, n)}…` : h
}

export function initials(name: string): string {
  const parts = name.split(/\s+/).filter(Boolean)
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return (parts[0][0] + parts[1][0]).toUpperCase()
}

/** Splits text on query words so matches can be wrapped in <mark>. */
export function splitHighlight(text: string, q: string): { t: string; hit: boolean }[] {
  const words = q
    .toLowerCase()
    .split(/\s+/)
    .map((w) => w.replace(/[^\p{L}\p{N}_.#-]/gu, ""))
    .filter((w) => w.length > 1)
  if (!words.length) return [{ t: text, hit: false }]
  const re = new RegExp(`(${words.map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi")
  return text
    .split(re)
    .filter((t) => t !== "")
    .map((t) => ({ t, hit: words.includes(t.toLowerCase()) }))
}

/** What an agent's request was, in words: [one, many]. Unknown tools fall back to their name. */
export const TOOL_LABEL: Record<string, [string, string]> = {
  search_memory: ["search", "searches"],
  recent_activity: ["recent-activity read", "recent-activity reads"],
  find_workflows: ["workflow list", "workflow lists"],
  get_workflow: ["workflow read", "workflow reads"],
  reconstruct_day: ["day summary", "day summaries"],
  activity_summary: ["activity overview", "activity overviews"],
  request_access: ["access request", "access requests"],
  my_access: ["access check", "access checks"],
  workflow_workspace: ["workspace action", "workspace actions"],
  forget: ["Forget", "Forgets"],
  draft_workflow: ["draft", "drafts"],
  team_context: ["team read", "team reads"],
  project_moments: ["project read", "project reads"],
  project_draft: ["status draft", "status drafts"],
}

export function toolCount(tool: string, n: number): string {
  const [one, many] = TOOL_LABEL[tool] ?? [tool.replace(/_/g, " "), tool.replace(/_/g, " ")]
  return `${n.toLocaleString()} ${n === 1 ? one : many}`
}

export function toolLabel(tool: string): string {
  return (TOOL_LABEL[tool] ?? [tool.replace(/_/g, " ")])[0]
}
