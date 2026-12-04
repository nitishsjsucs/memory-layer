// Skills (docs/control-api.md, "Skills"): learned skill drafts the skill learner saved, skill drafts made from workflows,
// skills installed into the agents' folders, and the learner routine itself. Field names are memoryd's.
import { request } from "./transport"
import type { Sample } from "./demo"

const enc = encodeURIComponent

/** Whether an installed file still holds exactly what the draft would install now. */
export type InstallFileState = "matches" | "differs" | "missing" | "unreadable" | "draft_deleted"

export interface SkillInstall {
  at: string
  paths: string[]
}

/** A quote the learner cited, rendered from memory as it is now (`sourceUnavailable` when memory no longer holds it). */
export interface LearnedEvidence {
  timestamp: string
  app: string
  source?: string
  ref: string
  quote?: string
  /** The moment's text as memory holds it now. */
  detail?: string
  window?: string | null
  sourceUnavailable?: boolean
}

export interface LearnedSkill {
  id: string
  name: string
  description: string
  instructions: string
  /** The learner's three checks: when to use it, a similar request that should not, a privacy or authority boundary. */
  scenarios: string[]
  createdAt: string
  updatedAt: string
  revision: number
  /** Set once the owner edits it: from then on the learner can no longer change it. */
  editedAt: string | null
  installed: SkillInstall | null
  by: string
  evidence: LearnedEvidence[]
  /** The learner may still improve it (written by the learner, unedited since). */
  yours: boolean
  installState: { path: string; state: InstallFileState }[]
}

export interface WorkflowSkill {
  name: string
  description: string
  instructions: string
  createdAt: string
  by: string
  installed: SkillInstall | null
  workflowRevision: number
  workflowId: string
  workflowTitle: string | null
  workflowExists: boolean
  installState: { path: string; state: InstallFileState }[]
}

export interface InstalledSkill {
  name: string
  source: "learned" | "workflow"
  skillId?: string
  workflowId?: string
  locations: { root: string; path: string; state: InstallFileState; installedAt: string | null }[]
}

export type RoutineRunState = "running" | "finished" | "failed" | "timed_out" | "stopped"

export interface RoutineRunCost {
  duration_ms?: number
  duration_api_ms?: number
  turns?: number
  input_tokens?: number
  output_tokens?: number
  cache_read_tokens?: number
  cache_write_tokens?: number
  usd?: number
}

export interface RoutineRun {
  id: string
  trigger: string
  state: RoutineRunState
  started_at: string | null
  finished_at: string | null
  calls: number
  note: string | null
  cost: RoutineRunCost | null
  error: string | null
  model: string | null
  driver: string | null
}

export type SkillLearner =
  | {
      available: true
      id: string
      name: string
      description: string
      client_id: string
      purpose: string
      tools: string[]
      timeout_s: number
      switch: string
      on: boolean
      on_by_default: boolean
      model: string
      default_model: string
      schedule: string
      default_schedule: string
      next_due: string | null
      state: "running" | "idle"
      last_run: RoutineRun | null
      recent: RoutineRun[]
      /** Sandbox only: how the replayable learner run was made. */
      sample?: Sample | null
    }
  | { available: false; id: string; client_id: string; refused: string }

export interface SkillsOverview {
  learned: LearnedSkill[]
  fromWorkflows: WorkflowSkill[]
  installed: InstalledSkill[]
  /** Names the owner dismissed: the learner never saves them again. */
  dismissed: { name: string; at: string | null }[]
  /** The folders Install writes into. */
  targets: string[]
  learner: SkillLearner
  /** Content-free notices: how many learned drafts Forget, an exclusion or retention deleted, newest first. */
  removals: { at: string; reason: string; count: number }[]
}

/** Request body for POST /v1/skills/{id}/edit. */
export interface SkillEdit {
  expected_revision?: number
  name?: string
  description?: string
  instructions?: string
}

export const skillsApi = {
  skills: () => request<SkillsOverview>("GET", "/v1/skills"),
  editSkill: (id: string, body: SkillEdit) => request<LearnedSkill>("POST", `/v1/skills/${enc(id)}/edit`, body),
  installLearnedSkill: (id: string) => request<LearnedSkill>("POST", `/v1/skills/${enc(id)}/install`),
  dismissSkill: (id: string) => request<{ dismissed: string; id: string }>("POST", `/v1/skills/${enc(id)}/dismiss`),
  setSkillLearnerSchedule: (schedule: string) => request<SkillLearner>("POST", "/v1/skills/learner", { schedule }),
  switchSkillLearner: (on: boolean) => request<unknown>("POST", "/v1/routines/skill-learner/switch", { on }),
  startSkillLearner: () => request<unknown>("POST", "/v1/routines/skill-learner/start"),
  stopSkillLearner: () => request<unknown>("POST", "/v1/routines/skill-learner/stop"),
  /** Sandbox only: replays the learner's sample run on the sample week, through its own token and checks (`learner.sample`). */
  replaySkillLearner: (pace?: number) => request<unknown>("POST", "/v1/demo/skills/replay", pace == null ? {} : { pace }),
}
