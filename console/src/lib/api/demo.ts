// Sandbox only (memoryd dev): the guided demo's routes under /v1/demo/.
import { request } from "./transport"
import { normReceipt, type Receipt } from "./receipts"
import type { IngestResult } from "./status"
import type { ProcedureKind, QualityGrade } from "./workflows"
import type { WorkflowAgentRun } from "./workflow-agents"

/**
 * How one of the sandbox's replayable runs was made, read from its fixture by memoryd (memoryd/samples.py): recorded from
 * a real model run, or written by hand in the shape a run takes. null outside the sandbox.
 */
export interface Sample {
  made: "by_hand" | "recorded"
  model: string | null
}

/** "recorded run" only for a fixture that says it was recorded; every other replay is a "sample run". */
export function sampleRunLabel(s: Sample | null | undefined): "recorded run" | "sample run" {
  return s?.made === "recorded" ? "recorded run" : "sample run"
}

export type DemoTool =
  | "search_memory"
  | "recent_activity"
  | "find_workflows"
  | "get_workflow"
  | "reconstruct_day"
  | "activity_summary"
  | "request_access"
  | "my_access"
  | "team_context"
  | "get_context"

/** What find_workflows / get_workflow release to an outside agent (see memoryd/workflows/release.py). */
export interface ReleasedWorkflow {
  id: string
  workflow?: string
  trigger?: string
  outcome?: string
  description?: string
  frequency?: string
  quality?: QualityGrade
  typical_minutes?: number
  timed_runs?: number
  partial?: boolean
  note?: string
  steps: {
    n: number
    name: string
    does?: string
    apps?: string[]
    procedure?: { kind: ProcedureKind; detail: string; quote?: string; time?: string; app?: string }[]
    open_questions?: string[]
  }[]
  steps_withheld?: number
  variations?: string[]
  handoffs?: string[]
  open_questions?: string[]
  limitations?: string[]
  bottlenecks?: { label: string; type: string; step: string; detail: string }[]
  timing?: { basis: string; average_minutes: number; min_minutes: number; max_minutes: number; runs: { from: string; to: string; what: string }[] }
  owner_notes?: string
}

/** What reconstruct_day releases to an agent. */
export interface ReleasedSession {
  minutes: number
  moments: number
  workflow?: string | null
  workflow_id?: string | null
  from?: string
  to?: string
  apps?: string[]
  first?: { window?: string; text?: string }
}

/** What an agent got back from the gate (the MCP tool result). */
export interface ToolAnswer {
  decision: "allow" | "deny" | "consent_pending" | "error"
  reason: string
  message?: string
  items?: { time?: string; app?: string; speaker?: string; window?: string; text: string }[]
  note?: string
  truncated?: boolean
  receipt_id?: number
  consent_id?: string
  retry_after_s?: number
  access?: unknown
  [k: string]: unknown
}

export interface DemoAgentResult {
  agent: string
  tool: DemoTool
  args: Record<string, unknown>
  result: ToolAnswer
  receipt: Receipt | null
}

export interface TamperResult {
  edited_seq: number
  edited: string
  copy: { ok: boolean; first_bad_seq: number | null; detail: string }
  original: { ok: boolean; count: number }
}

export const demoApi = {
  demoAgent: (agent: string, tool: DemoTool, args: Record<string, unknown> = {}) =>
    request<DemoAgentResult>("POST", "/v1/demo/agent", { agent, tool, args }).then((d) => ({
      ...d,
      receipt: d.receipt ? normReceipt(d.receipt) : null,
    })),
  demoReset: () => request<IngestResult>("POST", "/v1/demo/reset"),
  demoTamper: () => request<TamperResult>("POST", "/v1/demo/tamper"),
  /** Replays the recorded agent run on the sample week. Nothing is sent to a model. */
  demoReplayWorkflows: (pace = 0.35) => request<WorkflowAgentRun>("POST", "/v1/demo/workflows/replay", { pace }),
  demoVerifyTampered: () =>
    request<{ workflow: string; original: string | null; changed: { stage: number; from: string; to: string }; tampered: string | null }>(
      "POST",
      "/v1/demo/workflows/verify-tampered",
    ),
}
