// Shared project context: the owner's projects, teammates' notes for them and the project agent's drafts
// (docs/control-api.md, "Projects"). memoryd's own field names, unchanged.
import type { Sample } from "./demo"
import { enc, request } from "./transport"
import type { LibraryItem, ShareSource } from "./team"

export type NoteType = "decision" | "status" | "handoff"
export type StatusState = "done" | "in_progress" | "next" | "blocked"

export const STATUS_STATES: StatusState[] = ["in_progress", "done", "next", "blocked"]

export interface ProjectScope {
  name: string
  apps: string[]
  sites: string[]
  /** Window title patterns (* and ?); a plain word means "a title containing it". */
  windows: string[]
  keywords: string[]
}

export interface Project extends ProjectScope {
  id: string
  created: string
  updated: string
  /** The scope in one plain sentence. */
  scope: string
  /** Counts only: the owner's moments of the last 7 days the project covers, and how many the project agent could read. */
  week: { moments: number; readable: number | null; from: string; to: string } | null
  counts: { statuses: number; decisions: number; handoffs: number; drafts: number }
}

export interface ProjectNote extends LibraryItem {
  type: NoteType
  state: StatusState | null
  to: string | null
  text: string
}

export interface DraftCite {
  timestamp: string
  app: string
  ref: string
}

export interface DraftBullet {
  id: string
  text: string
  edited: boolean
  /** Added by the owner: based on nothing the agent cited. */
  by_owner: boolean
  /** What the bullet is based on: moments in the owner's memory (opened on the Memory screen; never shared). */
  cites: DraftCite[]
}

export interface ProjectDraft {
  id: string
  project_id: string
  project: string
  type: "status"
  state: StatusState
  bullets: DraftBullet[]
  created: string
  updated: string
  origin: "agent"
  published: { item_id: string; version: number; at: string }[]
  note_text: string
}

export type DigestRunState = "starting" | "running" | "finished" | "failed" | "timed_out" | "stopped"

export interface DigestRun {
  project_id: string
  started_at: string | null
  state: DigestRunState
  finished_at: string | null
  error: string | null
  draft_id: string | null
  /** Why memoryd dropped bullets, by bullet number: plain words, no content. */
  dropped: { bullet: number; reason: string }[]
  submissions: number
  driver: string | null
  model: string | null
}

export interface ProjectDetail extends Project {
  notes: { statuses: ProjectNote[]; decisions: ProjectNote[]; handoffs: ProjectNote[]; sent: ProjectNote[] }
  drafts: ProjectDraft[]
  run: DigestRun | null
}

export interface TeamReaders {
  /** Outside agents that can read team content now, and through which purpose. */
  agents: { id: string; name: string; purposes: { purpose: string; team_items: number; via: "policy" | "consent"; expires_at?: string }[] }[]
  /** Purposes any agent can ask for that include team content (the owner approves each request). */
  requestable: string[]
}

export interface DigestInfo {
  routine: string
  model: string
  running: boolean
  busy: string | null
  access: { max_items: number; max_chars: number; lookback_hours: number; fields: string[]; masked: string[] } | null
}

export interface ProjectsOverview {
  projects: Project[]
  /** Project names teammates write about that none of your projects has. */
  unmatched: string[]
  identity: { name: string } | null
  spaces: number
  readers: TeamReaders
  digest: DigestInfo | null
}

export interface DraftWithSource extends ProjectDraft {
  /** The share source the draft starts as (a status note; `draft` ties it to the draft's citations for Forget). */
  source: ShareSource
}

export const projectsApi = {
  projects: () => request<ProjectsOverview>("GET", "/v1/team/projects"),
  project: (id: string) => request<ProjectDetail>("GET", `/v1/team/projects/${enc(id)}`),
  createProject: (p: ProjectScope) => request<Project>("POST", "/v1/team/projects", p),
  updateProject: (id: string, p: ProjectScope) => request<Project>("POST", `/v1/team/projects/${enc(id)}`, p),
  deleteProject: (id: string) => request<{ deleted: string; drafts_removed: number }>("DELETE", `/v1/team/projects/${enc(id)}`),
  startDigest: (id: string) => request<{ run: DigestRun; routine: Record<string, unknown> }>("POST", `/v1/team/projects/${enc(id)}/draft`, {}),
  projectDraft: (id: string, did: string) => request<DraftWithSource>("GET", `/v1/team/projects/${enc(id)}/drafts/${enc(did)}`),
  editDraft: (id: string, did: string, body: { state?: StatusState; bullets?: { id?: string; text: string }[] }) =>
    request<DraftWithSource>("POST", `/v1/team/projects/${enc(id)}/drafts/${enc(did)}`, body),
  discardDraft: (id: string, did: string) => request<{ discarded: string }>("DELETE", `/v1/team/projects/${enc(id)}/drafts/${enc(did)}`),
  // Sandbox only (memoryd dev)
  demoTeamDecision: () =>
    request<{ member: string; item_id: string; type: NoteType; project: string; added: number }>("POST", "/v1/demo/team/decision", {}),
  demoTeamDraft: (projectId?: string) =>
    request<{ run: DigestRun; routine: Record<string, unknown>; sample?: Sample | null }>(
      "POST",
      "/v1/demo/team/draft",
      projectId ? { project_id: projectId } : {},
    ),
  demoTeamDraftPublish: (draftId?: string) =>
    request<{ item_id: string; version: number; draft_id: string; receipt_id: number | null }>(
      "POST",
      "/v1/demo/team/draft/publish",
      draftId ? { draft_id: draftId } : {},
    ),
  demoTeamContext: (agent?: string) =>
    request<{ agent: string; tool: string; result: Record<string, unknown>; receipt: Record<string, unknown> | null }>(
      "POST",
      "/v1/demo/team/context",
      agent ? { agent } : {},
    ),
}
