// Automate my work (docs/control-api.md, "Automations"): the automation finder, its proposals, and the automations the
// owner approved, with their results. Nothing here creates an automation except approveProposal().
import { enc, request } from "./transport"
import type { Sample } from "./demo"

/** What a run cost, when Claude Code reports it (memoryd/routines/runner.py). */
export interface RunCost {
  usd?: number | null
  turns?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  duration_ms?: number | null
}

export interface RoutineRunSummary {
  id: string
  trigger: string
  state: "running" | "finished" | "failed" | "stopped" | "timed_out" | string
  started_at: string | null
  finished_at: string | null
  calls?: number | null
  note?: string | null
  cost?: RunCost | null
  error?: string | null
  model?: string | null
  driver?: string | null
}

/** The finder as the routines board shows it (one routine, manual, off by default). */
export interface FinderView {
  id: string
  name: string
  description: string
  client_id: string
  model: string
  state: "running" | "idle"
  last_run: RoutineRunSummary | null
}

/** The workflow a proposal or automation is for, as the owner's console names it. */
export interface AutomationWorkflow {
  id: string
  title: string | null
  review_status: string
  steps: { n: number; name: string | null }[]
  step_count: number
}

/** memoryd's own count of how often the workflow's verified evidence shows it. */
export interface Recurrence {
  days: number
  occasions: number
  first_seen: string | null
  last_seen: string | null
  average_minutes: number | null
  timed_runs: number
}

/** What approving would write, byte for byte, and what the automation could read. */
export interface AutomationPreview {
  automation_id: string
  file: string
  path: string
  scope: string[]
  tools: string[]
  schedule: string
  model: string
  action: "create" | "repair"
  can_do: string
}

/** The finder's proposal. Its text is the model's (untrusted): shown as text, never as markup. */
export interface AutomationProposal {
  id: string
  status: "pending"
  created_at: string
  finder_run: string | null
  automation_id: string
  action: "create" | "repair"
  repairs: string | null
  workflow_id: string
  steps: number[]
  title: string
  does: string
  result: string
  benefit: string
  owner_keeps: string[]
  schedule: string
  schedule_reason: string | null
  tools: string[]
  prompt: string
  success_test: string
  coverage: string | null
  confidence: "high" | "medium" | "low"
  evidence: Recurrence | null
  workflow: AutomationWorkflow | null
  preview: AutomationPreview | null
  /** Why it can no longer be approved as it stands (the workflow changed, the automation it repairs is gone). */
  problem: string | null
  text_removed?: { reason: string; at: string } | null
}

export interface AutomationResult {
  run_id: string
  trigger: string
  state: string
  started_at: string | null
  finished_at: string | null
  text: string | null
  empty: boolean
  cost: RunCost | null
  /** The receipts its token left during this run. */
  receipts: number[]
  denied: number
  moments_read: number
  text_removed?: { reason: string; at: string } | null
}

export interface AutomationAccess {
  consent_id: string
  status: string
  purpose: string
  scope: string[]
}

export interface Automation {
  id: string
  client_id: string
  name: string | null
  loaded: boolean
  refused: string | null
  created_at: string
  approved_at: string
  repaired_at: string | null
  workflow_id: string
  workflow: AutomationWorkflow | null
  steps: number[]
  title: string
  does: string
  result: string
  benefit: string
  success_test: string
  coverage: string | null
  owner_keeps: string[]
  schedule_reason: string | null
  confidence: string
  suggested_schedule: string
  tools: string[]
  owner_fields: string[]
  evidence: Recurrence | null
  cost_total: { usd: number; runs: number }
  text_removed: { reason: string; at: string; fields?: string[] } | null
  /** The owner ended its access on Agents: memoryd switched it off, and refuses to switch it on or test it again. */
  access_ended?: { at: string; consent_id: string } | null
  on: boolean
  schedule: string
  model: string | null
  next_due: string | null
  state: "running" | "idle"
  last_run: RoutineRunSummary | null
  health: "new" | "ok" | "failing" | "empty"
  access: AutomationAccess | null
  last_result: AutomationResult | null
  results_count: number
  receipts: { agent: string }
  can_do: string
  // GET /v1/automations/{id} only:
  prompt?: string
  file?: string | null
  results?: AutomationResult[]
  runs?: RoutineRunSummary[] | null
}

export interface AutomationsStatus {
  finder: FinderView | null
  finder_scope: string[] | null
  proposals: AutomationProposal[]
  automations: Automation[]
  allowed_tools: { name: string; summary: string }[]
  models: Record<string, string>
  default_model: string
  /** What holds the one slot Memory Layer's own agents share, if anything. */
  running: string | null
  can_do: string
  /** Sandbox only: how the replayable finder run and test run were made. */
  samples?: { finder: Sample | null; test: Sample | null } | null
}

export interface WorkflowAutomationCheck extends Recurrence {
  workflow_id: string
  reviewed: boolean
  qualifies: boolean
  can_start: boolean
  reason: string | null
  automations: string[]
}

/** The owner's edits before approving: prompt, a narrower tool list, schedule, model. */
export interface ProposalEdits {
  prompt?: string
  tools?: string[]
  schedule?: string
  model?: string
}

export const automationsApi = {
  automations: () => request<AutomationsStatus>("GET", "/v1/automations"),
  automation: (id: string) => request<Automation>("GET", `/v1/automations/${enc(id)}`),
  findAutomation: (body: { workflow_id?: string; model?: string } = {}) =>
    request<FinderView>("POST", "/v1/automations/find", body),
  workflowAutomationCheck: (workflowId: string) =>
    request<WorkflowAutomationCheck>("GET", `/v1/automations/workflows/${enc(workflowId)}`),
  previewProposal: (id: string, edits: ProposalEdits) =>
    request<AutomationPreview>("POST", `/v1/automations/proposals/${enc(id)}/preview`, edits),
  approveProposal: (id: string, edits: ProposalEdits) =>
    request<Automation>("POST", `/v1/automations/proposals/${enc(id)}/approve`, edits),
  dismissProposal: (id: string) => request<{ dismissed: string }>("POST", `/v1/automations/proposals/${enc(id)}/dismiss`),
  editAutomation: (id: string, edits: ProposalEdits) => request<Automation>("POST", `/v1/automations/${enc(id)}/edit`, edits),
  switchAutomation: (id: string, on: boolean) => request<Automation>("POST", `/v1/automations/${enc(id)}/switch`, { on }),
  testRunAutomation: (id: string) => request<Automation>("POST", `/v1/automations/${enc(id)}/run`),
  deleteAutomation: (id: string) => request<{ deleted: string }>("DELETE", `/v1/automations/${enc(id)}`),
  // Sandbox only (memoryd dev): replays of the sample runs (`samples` says how each was made).
  demoProposeAutomation: (pace = 0.3) => request<unknown>("POST", "/v1/demo/automations/propose", { pace }),
  demoRunAutomation: (id: string, pace = 0.3) => request<unknown>("POST", `/v1/demo/automations/${enc(id)}/run`, { pace }),
}
