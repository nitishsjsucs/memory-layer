// The workflow catalog that Memory Layer's workflow agents keep, and what the owner does with it.
// Field names are memoryd's own: the catalog is camelCase, request bodies are snake_case.
import { enc, qs, request } from "./transport"
import type { Source } from "./memory"

export type ProcedureKind = "action" | "input" | "output" | "decision" | "check"
export type ReviewStatus = "unreviewed" | "needs_edits" | "reviewed"
export type QualityGrade = "strong" | "good" | "limited"

/** A moment a workflow cites, as the owner sees it (detail is the masked text the agents could read). */
export interface EvidencePoint {
  timestamp: string
  app: string
  source: Source
  ref: string
  speaker?: string
  detail?: string
  window?: string
}

/** One observed action, input, output, decision or check, with the exact quote it was verified against. */
export interface ProcedureItem {
  kind: ProcedureKind
  text: string
  /** Absent when the moment expired under retention (`expired`) or memory no longer holds it (`sourceUnavailable`). */
  quote?: string
  timestamp: string
  app: string
  ref: string
  /** Its moment expired under the retention setting: the claim stays, the quote is gone. */
  expired?: boolean
  /** Its moment is no longer in memory, so the quote is not shown. */
  sourceUnavailable?: boolean
  /** The owner's: true when they edited it, "variables" when they made a variable in it. Agents keep off both. */
  userEdited?: boolean | "variables"
}

export interface TimingBoundary {
  timestamp: string
  app: string
  quote?: string
  ref: string
  expired?: boolean
  sourceUnavailable?: boolean
}

export interface TimingRun {
  start: TimingBoundary
  end: TimingBoundary
  summary: string
}

/** Elapsed time between two verified moments, including pauses. Computed by memoryd, never by a model. */
export interface Timing {
  basis: "estimated-elapsed"
  sampleCount: number
  averageMinutes: number
  minMinutes: number
  maxMinutes: number
  runs: TimingRun[]
}

export interface Stage {
  name: string
  description: string
  timing: Timing | null
  procedure: ProcedureItem[]
  openQuestions: string[]
  apps: string[]
  confidence: number
  observedOccurrences: number
  observedDays: number
  evidence: EvidencePoint[]
  userEdited?: boolean | "variables"
  /** Forget or a new exclusion removed all of this step's evidence. Not shared with agents. */
  evidenceDeleted?: boolean
  /** All of this step's evidence expired under retention. Not shared with agents. */
  evidenceExpired?: boolean
}

/** Why a reviewed workflow is no longer reviewed (memoryd sets it; setting a review status clears it). */
export interface ReviewReset {
  reason: "changed" | "evidence_deleted"
  note: string
  at: string
  revision: number
  reviewedRevision?: number
}

/** How many references a workflow lost, and when. */
export interface EvidenceTally {
  count: number
  at: string
}

/** Text removed because it repeated deleted evidence: field paths ("description", "stages[1].procedure"), never the text. */
export interface TextRemoved {
  at: string
  reason: "forget" | "excluded" | string
  fields: string[]
  /** Required names replaced: "title" became "Untitled workflow", "stages[2].name" became "Step 3". */
  renamed: string[]
}

/** Whether outside agents can be given a workflow at all (memoryd applies the gate's own rule), and why not. */
export interface Sharing {
  shared: boolean
  reason: "unreviewed" | "needs_edits" | "archived" | null
  /** Detail only: for each step, whether it could be released at all (false once its evidence is gone). */
  steps?: boolean[]
}

/** The fields a workflow carries about what happened to it, in the list and in the full record. */
export interface WorkflowMarkers {
  reviewReset?: ReviewReset | null
  evidenceDeleted?: EvidenceTally | null
  evidenceExpired?: EvidenceTally | null
  textRemoved?: TextRemoved | null
  userEditedAt?: string | null
}

export interface Bottleneck {
  label: string
  stage: string
  type: "waiting" | "switching" | "rework" | "handoff" | "unclear"
  control: "direct" | "influence" | "external" | "required"
  controlReason: string
  detail: string
  confidence: number
  evidence: { timestamp: string; app: string; ref: string }
}

export interface Quality {
  grade: QualityGrade
  evidenceCount: number
  distinctDays: number
  stageEvidenceCoverage: number
  repeatedStageCoverage: number
  reasons: string[]
}

export type VariableKind = "input" | "output"

/** A moment a variable's example value came from. */
export interface VariableSource {
  ref: string
  timestamp: string
}

/**
 * One run's value of a variable, as captured text. A field path names where it was selected: "trigger",
 * "stages[1].description", "stages[1].procedure[0]" (zero-based).
 */
export interface VariableExample {
  /** Absent when memory no longer holds a moment it came from (`sourceUnavailable`). */
  value?: string
  field: string
  sources: VariableSource[]
  /** The fields where this value was replaced by the variable's name (deleting the variable puts it back there). */
  appliedIn?: string[]
  sourceUnavailable?: boolean
  /**
   * The value is in no verified quote, so `sources` are every moment its step (or, for a workflow-level field, the
   * workflow) cites: forgetting any of them removes the example.
   */
  unquoted?: boolean
}

/** Something that changes between runs, made or accepted by the owner. The text writes it as "{name}". */
export interface WorkflowVariable {
  id: string
  kind: VariableKind
  name: string
  description: string
  examples: VariableExample[]
  createdAt: string
  /** Accepted from the workflow agents' suggestion. */
  suggested?: boolean
  /** The field paths whose text writes "{name}" (memoryd computes it for the owner's view). */
  uses?: string[]
}

/** A variable the workflow agents proposed: every example was found in a verified quote of the step it names. */
export interface VariableSuggestion {
  id: string
  kind: VariableKind
  name: string
  description: string
  examples: VariableExample[]
}

/** One owner operation on a workflow's variables (the request body below, less the revision). */
export type VariableOp =
  | { action: "create"; name: string; kind: VariableKind; description?: string; field: string; value: string; everywhere?: boolean }
  | { action: "add_example"; variable_id: string; field: string; value: string; everywhere?: boolean }
  | { action: "update"; variable_id: string; name?: string; kind?: VariableKind; description?: string }
  | { action: "remove_example"; variable_id: string; example: number }
  | { action: "apply"; variable_id: string }
  | { action: "delete"; variable_id: string }
  | { action: "accept"; suggestion_id: string; name?: string; kind?: VariableKind; description?: string; everywhere?: boolean }
  | { action: "dismiss"; suggestion_id: string }

/** Request body for POST /v1/workflows/{id}/variables: refused (409) when `expected_revision` is stale. */
export type VariableAction = VariableOp & { expected_revision: number }

export interface CatalogWorkflow extends WorkflowMarkers {
  id: string
  title: string
  description: string
  trigger: string
  outcome: string
  frequency: string
  repetitions: number
  confidence: number
  apps: string[]
  people: string[]
  teams: string[]
  handoffs: string[]
  variations: string[]
  openQuestions: string[]
  limitations: string[]
  captureSequence: { timestamp: string; app: string; ref: string }[]
  timing: Timing | null
  stages: Stage[]
  bottlenecks: Bottleneck[]
  evidence: EvidencePoint[]
  quality: Quality
  evidenceStatus: "supported-steps" | "candidate"
  revision: number
  createdAt: string
  lastReviewedAt: string
  lastChangedBy: "review" | "owner" | string
  reviewStatus: ReviewStatus
  reviewNote?: string
  archived?: boolean
  userEdits?: Record<string, boolean | "variables">
  userCorrection?: string | null
  /** memoryd asked the workflow agents to rewrite it (evidence deleted, or the owner left notes); cleared when they do. */
  needsWorkflowReview?: boolean
  userEditedAt?: string
  correctedAt?: string
  restoredFrom?: number
  /** The owner's variables. Newer memoryd only. */
  variables?: WorkflowVariable[]
  /** What the workflow agents suggest, until the owner uses or dismisses it. Newer memoryd only. */
  variableSuggestions?: VariableSuggestion[]
  /** Suggestion names the owner dismissed (lowercase): not offered again. */
  dismissedVariables?: string[]
}

export interface WorkflowSummary extends WorkflowMarkers {
  id: string
  title: string
  description: string
  trigger: string
  outcome: string
  frequency: string
  repetitions: number
  apps: string[]
  people: string[]
  quality: Quality
  evidenceStatus: CatalogWorkflow["evidenceStatus"]
  stageCount: number
  stagesWithProcedure: number
  averageMinutes: number | null
  timedRuns: number
  openQuestions: number
  reviewStatus: ReviewStatus
  archived: boolean
  needsWorkflowReview: boolean
  userEdited: boolean
  lastReviewedAt: string
  createdAt: string
  revision: number
  lastChangedBy: string
  /** Newer memoryd only. */
  sharing?: Sharing
  /** How many variables the owner has, and how many the agents suggest. Newer memoryd only. */
  variables?: number
  variableSuggestions?: number
}

export interface WorkflowList {
  revision: number
  checkedThrough: string | null
  analyzedAt: string | null
  archivedCount: number
  workflows: WorkflowSummary[]
}

export interface SkillDraft {
  name: string
  description: string
  instructions: string
  workflowId: string
  workflowRevision: number
  createdAt: string
  by: string
  installed?: { at: string; paths: string[] }
}

export interface GuideDraft {
  title: string
  summary: string
  prerequisites: string[]
  steps: { title: string; instruction: string; expectedResult: string; sourceStage: string }[]
  exceptions: string[]
  completion: string[]
  questions: string[]
  /** The workflow's variables by name (no example values), when it has any. */
  inputsAndOutputs?: { name: string; kind: VariableKind; description: string; usedIn: string[] }[]
  workflowId: string
  workflowRevision: number
  createdAt: string
  by: string
}

export interface WorkflowDetail {
  workflow: CatalogWorkflow
  versions: { revision: number; savedAt: string; by: string }[]
  skill: SkillDraft | null
  guide: GuideDraft | null
  /** Newer memoryd only. */
  sharing?: Sharing
}

/** Request body for POST /v1/workflows/{id}/edit. */
export interface WorkflowEdit {
  expected_revision: number
  title?: string
  description?: string
  trigger?: string
  outcome?: string
  archived?: boolean
  review_status?: ReviewStatus
  review_note?: string
  restore_revision?: number
  stages?: { name?: string; description?: string; remove?: boolean }[]
}

export interface Star {
  id: string
  start: string
  end: string
  note: string | null
  createdAt: string
}

export interface DaySession {
  start: string
  end: string
  minutes: number
  apps: string[]
  moments: number
  ids: string[]
  workflow: string | null
  workflow_id: string | null
  first: { ref: string; ts: string; app: string | null; window: string | null; text: string }
}

export interface DayView {
  date: string
  moments: number
  sessions: DaySession[]
  stars: Star[]
}

export interface WorkflowProfile {
  about?: string
  updatedAt?: string
}

export const workflowsApi = {
  workflows: (p: { q?: string; archived?: boolean } = {}) =>
    request<WorkflowList>("GET", `/v1/workflows${qs({ q: p.q, archived: p.archived ? 1 : undefined })}`),
  workflow: (id: string) => request<WorkflowDetail>("GET", `/v1/workflows/${enc(id)}`),
  editWorkflow: (id: string, body: WorkflowEdit) =>
    request<{ workflow: CatalogWorkflow }>("POST", `/v1/workflows/${enc(id)}/edit`, body),
  /** One owner operation on a workflow's variables; answers with the workflow as the owner sees it. */
  workflowVariables: (id: string, body: VariableAction) =>
    request<{ workflow: CatalogWorkflow }>("POST", `/v1/workflows/${enc(id)}/variables`, body),
  correctWorkflow: (id: string, correction: string | null, answers?: { question: string; answer: string }[]) =>
    request<{ workflow: CatalogWorkflow }>("POST", `/v1/workflows/${enc(id)}/correct`, { correction, answers }),
  workflowMarkdown: (id: string) => request<{ markdown: string }>("GET", `/v1/workflows/${enc(id)}/markdown`),
  draftWorkflow: <K extends "skill" | "sop">(id: string, kind: K) =>
    request<K extends "skill" ? SkillDraft : GuideDraft>("POST", `/v1/workflows/${enc(id)}/draft`, { kind }),
  installSkill: (id: string) => request<SkillDraft>("POST", `/v1/workflows/${enc(id)}/install-skill`),
  /** The folders Install writes SKILL.md into. Newer memoryd only: older ones answer 404. */
  skillTargets: () => request<{ targets: string[] }>("GET", "/v1/workflows/skill-targets"),
  workflowProfile: () => request<WorkflowProfile>("GET", "/v1/workflows/profile"),
  setWorkflowProfile: (about: string) => request<{ about: string; updatedAt: string }>("POST", "/v1/workflows/profile", { about }),
  workflowDay: (day: string) => request<DayView>("GET", `/v1/workflows/day${qs({ day })}`),
  starSession: (start: string, end: string, note?: string) => request<Star>("POST", "/v1/workflows/stars", { start, end, note }),
  unstarSession: (id: string) => request<{ deleted: string }>("POST", "/v1/workflows/stars", { delete: id }),
}
