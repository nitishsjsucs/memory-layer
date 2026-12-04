// Home: what waits for the owner, what each outside agent asked for today, and how the workflow agents are doing.
// One read (GET /v1/home); capture and memory status come from /v1/status, which the console already polls.
import { request } from "./transport"
import type { Decision } from "./receipts"
import type { ReviewStatus, WorkflowMarkers } from "./workflows"

export interface HomeConsent {
  id: string
  client_id: string
  agent_name: string
  purpose: string
  requested_at: string
  request_expires_at: string | null
  requests: number
}

export interface HomeWorkflow extends WorkflowMarkers {
  id: string
  title: string
  revision: number
  reviewStatus: ReviewStatus
  /** Evidence group only: when Forget, an exclusion or retention last changed it. */
  at?: string
}

export interface HomeGroup<T> {
  /** The whole count; `items` are the first few. */
  count: number
  items: T[]
}

export interface AgentToday {
  id: string
  name: string
  status: string // "active" | "revoked" | "unknown"
  requests: number
  allowed: number
  refused: number
  asked: number
  /** Items released, summed over today's receipts. */
  released: number
  tools: Record<string, number>
  last: { seq: number; ts: string; tool: string; purpose: string | null; decision: Decision; released: number } | null
}

export interface HomeSummary {
  now: string
  today_from: string
  needs_you: {
    consent: HomeGroup<HomeConsent>
    /** Changed by the workflow agents since the owner reviewed it. */
    changed: HomeGroup<HomeWorkflow>
    /** Changed by Forget, an exclusion or retention since the owner last acted on it. */
    evidence: HomeGroup<HomeWorkflow>
    /** New, never reviewed. */
    unreviewed: HomeGroup<HomeWorkflow>
    questions: HomeGroup<{ id: string; title: string; count: number; first: string }> & { workflows: number }
  }
  agents_today: AgentToday[]
  workflows: {
    count: number
    archived: number
    shared: number
    revision: number
    checked_through: string | null
    running: boolean
    enabled: boolean
    schedule_hours: number | null
    /** The last update stopped short (or was stopped): starting again resumes it. */
    resumable: boolean
    last_run: { state: string; started_at: string | null; finished_at: string | null; changes: { created: number; updated: number } | null; error: string | null } | null
  }
}

export const homeApi = {
  home: () => request<HomeSummary>("GET", "/v1/home"),
}
