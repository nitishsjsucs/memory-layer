// Status, pause, forget and ingest.
import { qs, request } from "./transport"
import type { Source } from "./memory"

export interface ProcessResources {
  cpu_pct: number
  cpu_pct_machine: number
  rss_mb: number
}

export interface Status {
  paused: boolean
  paused_until: string | null
  retrieval: string
  /** True only in the sample-day sandbox (memoryd dev), where the guided demo can run. */
  demo?: boolean
  search?: string
  policy: { version: number; sha256: string }
  index: {
    moments: number
    by_source: Partial<Record<Source, number>>
    first: string | null
    last: string | null
    last_ingest: string | null
    excluded_total: number
    /** Near-duplicate grabs merged into earlier moments, in total. */
    merged_total?: number
  }
  capture: { ok: boolean; url: string; error: string | null; recording?: { screen: boolean; audio: boolean } | null }
  consent_pending: number
  /** Active outside agents (Memory Layer's own are not counted). */
  agents: number
  receipts: number
  /** The catalog's revision and counts. Newer memoryd only. */
  workflows?: { revision: number; count: number; unreviewed: number; running: boolean }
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

/** Counts from a store's forget callback: numbers, possibly nested one level (memoryd/stores.py). */
export type ForgetCounts = Record<string, number | Record<string, number> | unknown>

export interface ForgetResult {
  from: string
  to: string
  index: {
    moments: number
    by_source: Partial<Record<Source, number>>
    /** The workflow side: workflows whose citations changed, drafts emptied, skill drafts dropped, the agents' log cleared. */
    workflow_citations?: { workflows?: number; drafts?: number; skill_drafts?: number; agent_log?: number }
  }
  /** What the capture service deleted (frames_deleted, audio_transcriptions_deleted, …), or null when it could not. */
  capture: Record<string, number> | null
  capture_error: string | null
  /** Every other registered store that removed something, by store name. */
  stores?: Record<string, ForgetCounts>
  /** Stores that failed, by name. The rest still ran, and the range is never ingested again. */
  errors?: Record<string, string>
  receipt_id: number
}

/** What a Forget would remove (GET /v1/forget/preview). Nothing is removed by asking. */
export interface ForgetPreview {
  from: string
  to: string
  moments: number
  by_source: Partial<Record<Source, number>>
  first: string | null
  last: string | null
  workflows: {
    id: string
    title: string
    archived: boolean
    reviewStatus: "unreviewed" | "needs_edits" | "reviewed"
    shared: boolean
    /** How many of the moments it cites Forget would delete. */
    moments: number
    /** Nothing would be left: the workflow is deleted with its versions. */
    deleted: boolean
    skill: boolean
    guide: boolean
  }[]
  agent_drafts: number
  stars: number
  agents_running: boolean
  /** skill learning: the learned skill drafts this Forget deletes. Newer memoryd only. */
  skills?: { id: string; name: string }[]
}

export interface Health {
  ok?: boolean
  [k: string]: unknown
}

export const statusApi = {
  health: () => request<Health>("GET", "/health"),
  status: () => request<Status>("GET", "/v1/status"),
  pause: (minutes: number | null) => request<PauseState>("POST", "/v1/pause", { minutes }),
  resume: () => request<PauseState>("POST", "/v1/resume"),
  forget: (lastMinutes: number) => request<ForgetResult>("POST", "/v1/forget", { last_minutes: lastMinutes }),
  forgetRange: (from: string, to: string) => request<ForgetResult>("POST", "/v1/forget", { from, to }),
  forgetPreview: (p: { from: string; to: string } | { lastMinutes: number }) =>
    request<ForgetPreview>(
      "GET",
      `/v1/forget/preview${"lastMinutes" in p ? qs({ last_minutes: p.lastMinutes }) : qs({ from: p.from, to: p.to })}`,
    ),
  ingest: () => request<IngestResult>("POST", "/v1/ingest"),
}

/**
 * Changes whenever the stored moments change: added, merged into, or removed. The Memory screen reloads only when this
 * moves; `last_ingest` alone moves on every ingest pass, even one that added nothing.
 */
export function memoryVersion(s: Status | null): string | null {
  if (!s) return null
  const i = s.index
  return `${i.moments}|${i.first ?? ""}|${i.last ?? ""}|${i.merged_total ?? ""}`
}
