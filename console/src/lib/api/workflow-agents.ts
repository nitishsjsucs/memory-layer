// Memory Layer's own workflow agents (discover, deepen, review, maintain): their state, runs and settings.
// Not to be confused with outside agents (./agents.ts), which only read through their grants.
import { request } from "./transport"
import type { Sample } from "./demo"

export type WorkflowAgentTask = "discover" | "deepen" | "review" | "maintain"

export interface WorkflowAgentActivity {
  at: string
  task: WorkflowAgentTask
  label: string
  status: "running" | "complete" | "error"
  detail?: string
}

export interface WorkflowAgentRun {
  id: string
  trigger: string
  state: "queued" | "processing" | "complete" | "incomplete" | "failed"
  started_at: string | null
  finished_at: string | null
  current: { task: WorkflowAgentTask; label: string; since: string } | null
  activity: WorkflowAgentActivity[]
  runs: { task: WorkflowAgentTask; started: string; finished?: string; status: string; calls: number }[]
  changes: { created: number; updated: number } | null
  error: string | null
  error_code: string | null
  driver: string
  model: string | null
}

export interface DraftHistory {
  agent: WorkflowAgentTask
  note: string
  revision: number
  to: WorkflowAgentTask | null
  at: string
}

export interface WorkspaceDraft {
  id: string
  status: "open" | "published" | "rejected"
  assignee: WorkflowAgentTask | null
  title: string | null
  history: DraftHistory[]
  decision?: string | null
  rejections: { reason: string; at: string }[]
  workflowId?: string | null
}

export interface WorkflowAgentSettings {
  enabled: boolean
  model: string
  schedule_hours: number
  notified_at: string | null
}

export interface WorkflowAgentsStatus {
  /** Sandbox only: how the replayable agent run was made (the workflow agents' week is a real recording). */
  sample?: Sample | null
  settings: WorkflowAgentSettings
  models: Record<string, string>
  running: boolean
  run: WorkflowAgentRun | null
  checkedThrough: string | null
  catalogRevision: number
  cycle: {
    id: string
    status: "running" | "paused" | "complete"
    start: string
    end: string
    startedAt: string
    completedAt?: string
    pausedAt?: string
    finished: Partial<Record<WorkflowAgentTask, boolean>>
    changes: { created: number; updated: number }
    notes?: Partial<Record<WorkflowAgentTask, string>>
  } | null
  ready: Record<WorkflowAgentTask, boolean>
  canFinish: boolean
  drafts: WorkspaceDraft[]
}

export const workflowAgentsApi = {
  workflowAgents: () => request<WorkflowAgentsStatus>("GET", "/v1/workflows/agents"),
  runWorkflowAgents: () => request<WorkflowAgentRun>("POST", "/v1/workflows/agents/run", { trigger: "manual" }),
  stopWorkflowAgents: () => request<WorkflowAgentRun>("POST", "/v1/workflows/agents/stop"),
  setWorkflowAgentSettings: (body: Partial<Pick<WorkflowAgentSettings, "enabled" | "model" | "schedule_hours">>) =>
    request<WorkflowAgentSettings>("POST", "/v1/workflows/agents/settings", body),
}
