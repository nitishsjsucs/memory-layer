// Words and tones the Workflows screen uses for memoryd's values. One place, so the panels agree.
import type { ProcedureKind, QualityGrade, ReviewStatus, WorkflowAgentRun, WorkflowAgentTask } from "@/lib/api"
import type { Tone } from "@/components/bits"

export const GRADE: Record<QualityGrade, { tone: Tone; label: string }> = {
  strong: { tone: "ok", label: "Strong evidence" },
  good: { tone: "outline", label: "Good evidence" },
  limited: { tone: "warn", label: "Limited evidence" },
}

export const REVIEW: Record<ReviewStatus, { tone: Tone; label: string }> = {
  unreviewed: { tone: "muted", label: "Not reviewed" },
  needs_edits: { tone: "warn", label: "Needs edits" },
  reviewed: { tone: "ok", label: "Reviewed by you" },
}

export const KIND: Record<ProcedureKind, string> = {
  action: "Do",
  input: "Input",
  output: "Output",
  decision: "Decide",
  check: "Check",
}

/** The four workflow agents, in the order they hand work on. */
export const ROLES: { task: WorkflowAgentTask; name: string; does: string }[] = [
  { task: "discover", name: "Discover", does: "Surveys the period and proposes each job you seem to repeat." },
  { task: "maintain", name: "Maintain", does: "Rechecks saved workflows against new work and your corrections." },
  { task: "deepen", name: "Deepen", does: "Reads each occurrence in full and writes the steps, timing and variations." },
  { task: "review", name: "Review", does: "Rereads the sources itself, then publishes or rejects. memoryd verifies every quote." },
]

export const TASK_NAME: Record<WorkflowAgentTask, string> = { discover: "Discover", deepen: "Deepen", review: "Review", maintain: "Maintain" }

export const RUN_STATE: Record<WorkflowAgentRun["state"], { tone: Tone; label: string }> = {
  queued: { tone: "muted", label: "Starting" },
  processing: { tone: "ok", label: "Working" },
  complete: { tone: "ok", label: "Up to date" },
  incomplete: { tone: "warn", label: "Not finished" },
  failed: { tone: "bad", label: "Failed" },
}

export function minutes(n: number | null | undefined): string | null {
  if (n == null) return null
  return n < 1 ? "under a minute" : `about ${Math.round(n)} min`
}

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`
