// Team spaces: learning from each other (docs/control-api.md, "Team"). memoryd's own field names, unchanged.
import { enc, qs, request } from "./transport"
import type { ProcedureKind } from "./workflows"
import type { Sample } from "./demo"

export interface TeamIdentity {
  member_id: string
  name: string
  /** The member id in eight groups of four: read it to a teammate before they pin you. */
  fingerprint: string
  created: string
}

export interface TeamSpace {
  id: string
  name: string
  path: string
  joined: string | null
  reachable: boolean
  /** How many members you pinned in this space. */
  pinned: number
  /** How many items you shared in this space. */
  shared: number
}

export interface Rejection {
  file: string
  code: string
  reason: string
}

export interface ScanSpaceReport {
  space: string
  name: string
  added: number
  updated: number
  removed: number
  unchanged: number
  new_members: TeamMember[]
  unpinned: number
  changed_cards: string[]
  rejected: Rejection[]
  error?: string
}

export interface ScanReport {
  at: string
  spaces: ScanSpaceReport[]
  added: number
  updated: number
  removed: number
  rejected: number
}

export interface TeamOverview {
  identity: TeamIdentity | null
  spaces: TeamSpace[]
  /** The owner has shared at least once (a team_share receipt exists). */
  shared_before: boolean
  /** The limit of withdrawing, stated before the first share. */
  notice: string
  last_scan: ScanReport | null
  /** `sample`: sandbox only, how the replayable suggestion run was made. */
  suggest: { routine: string; model: string; running: boolean; busy: string | null; sample?: Sample | null }
}

export interface TeamMember {
  member_id: string
  name: string
  fingerprint: string
  created: string
  me?: boolean
  pinned?: boolean
  card_changed?: boolean
  card_missing?: boolean
}

export interface TeamMembers {
  space: string
  members: TeamMember[]
  rejected: Rejection[]
}

export interface PinResult {
  space: string
  member: TeamMember
  rewrapped: string[]
  receipt_id: number | null
}

export interface UnpinResult {
  space: string
  member: TeamMember
  removed_from_library: number
  rewrapped: string[]
  folder_reachable: boolean
  suggestions_removed: number
}

/* ---------------------------------------------------------------- sharing */

export type ShareSource =
  | { kind: "workflow" | "skill"; id: string }
  | { kind: "note"; type: "decision" | "status" | "handoff"; project: string; text: string; state?: string; to?: string; draft?: string }

export type BlockId =
  | "overview"
  | "steps"
  | "variables"
  | "variations"
  | "handoffs"
  | "quotes"
  | "timing"
  | "variable_examples"
  | "open_questions"
  | "skill"
  | "note"

export interface ShareOptions {
  blocks?: Partial<Record<BlockId, boolean>>
  edits?: Partial<Record<BlockId, unknown>>
  project?: string
}

export interface ShareBody {
  space?: string
  source: ShareSource
  options?: ShareOptions
}

export interface OverviewValue {
  title: string
  description: string
  trigger: string
  outcome: string
  apps: string[]
}

export interface StepValue {
  name: string
  description: string
  apps: string[]
  procedure: { kind: ProcedureKind; text: string }[]
}

export interface PreviewBlock {
  id: BlockId
  label: string
  default: boolean
  on: boolean
  available: boolean
  editable: boolean
  included: boolean
  edited: boolean
  /** The block's masked value, in the shape an edit takes. */
  value: unknown
}

export interface SharePreview {
  space: string
  space_name: string
  kind: "workflow" | "skill" | "note"
  item_id: string
  version: number
  update: boolean
  body: Record<string, unknown>
  /** The exact bytes that will be sealed, as text. */
  plaintext: string
  size: number
  limit: number
  too_large: boolean
  sha256: string
  confirm: string
  mask_counts: Record<string, number>
  blocks: PreviewBlock[]
  quotes: { ref: string; ts: string | null; chars: number }[]
  recipients: { member_id: string; name: string }[]
  rendering: string
  notice: string
}

export interface ShareResult {
  space: string
  item_id: string
  version: number
  kind: string
  size: number
  update: boolean
  recipients: string[]
  receipt_id: number | null
}

export type ChangeReason = "changed" | "evidence_deleted" | "not_reviewed" | "edited" | "archived" | "gone"

export interface SharedItem {
  id: string
  space: string
  kind: "workflow" | "skill" | "note"
  version: number
  size: number
  shared_at: string | null
  updated_at: string | null
  source: { kind: string; id?: string; revision?: number; type?: string; draft?: string; project_id?: string } | null
  source_title: string | null
  title: string | null
  recipients: { member_id: string; name: string }[]
  changed_since_shared: boolean
  change: { reason: ChangeReason; detail: string; note: string } | null
}

export interface WithdrawResult {
  space: string
  item_id: string
  kind: string
  folder_written: boolean
  error: string | null
  receipt_id: number | null
}

/* ---------------------------------------------------------------- reading */

export interface LibraryItem {
  id: string
  space: string
  author: string
  author_name: string | null
  own: boolean
  kind: "workflow" | "skill" | "note"
  version: number
  created: string | null
  received: string | null
  title: string
  project: string | null
  edited: boolean
  size: number | null
  verification: string | null
  /** The one of your reviewed workflows this is the same job as. */
  match: { workflow_id: string; title: string; overlap: number } | null
  /** When no reviewed workflow matches: yours that would, but is not reviewed yet (only reviewed ones are compared). */
  unreviewed_match?: { workflow_id: string; title: string; overlap: number; reviewStatus: string } | null
  /** When you kept this skill as a draft. */
  kept: string | null
}

export interface TeamLibrary {
  items: LibraryItem[]
  /** Your reviewed workflows, the ones items are matched against. */
  workflows: { id: string; title: string }[]
}

export interface LibraryItemFull extends LibraryItem {
  content: Record<string, unknown>
  rendering: string
}

export interface TimingDiff {
  left_minutes: number
  right_minutes: number
  difference_minutes: number
}

export interface CompareRow {
  status: "both" | "left_only" | "right_only"
  left: number | null
  right: number | null
  left_name: string | null
  right_name: string | null
  similarity?: number
  timing?: TimingDiff
}

export interface TeamCompare {
  workflow: { id: string; title: string }
  item: LibraryItem
  labels: { left: string; right: string }
  method: string
  threshold: number
  left: { title: string | null; steps: { n: number; name: string }[]; minutes: number | null }
  right: { title: string | null; steps: { n: number; name: string }[]; minutes: number | null }
  rows: CompareRow[]
  both: { left: number; right: number; similarity: number }[]
  left_only: number[]
  right_only: number[]
  timing: TimingDiff | null
  summary: string
}

/* ---------------------------------------------------------------- suggestions */

export interface Suggestion {
  id: string
  workflow_id: string
  item_id: string
  author_name: string | null
  item_title: string | null
  item_version: number
  their_step: number
  their_step_name: string | null
  quote: string
  your_step: number | null
  your_step_name: string | null
  what: string
  why: string
  created: string
  state: "new" | "adopted"
  adopted_at: string | null
  note: string | null
}

export type SuggestRunState = "starting" | "running" | "finished" | "failed" | "timed_out" | "stopped"

export interface SuggestRun {
  workflow_id: string
  item_id: string
  started_at: string | null
  state: SuggestRunState
  finished_at: string | null
  error: string | null
  accepted: number
  dropped: { their_step?: number | null; reason: string }[]
  driver: string | null
  model: string | null
}

export interface TeamSuggestions {
  suggestions: Suggestion[]
  run: SuggestRun | null
  running: boolean
  model: string
  routine: string
  /** Sandbox only: how the replayable suggestion run was made. */
  sample?: Sample | null
}

export interface StartSuggestResult {
  run: SuggestRun
  routine: Record<string, unknown>
}

export interface AdoptResult {
  suggestion: Suggestion
  note: string
  workflow_id: string
}

export interface DemoPublishResult {
  member: string
  item_id: string
  title: string
}

export const teamApi = {
  team: () => request<TeamOverview>("GET", "/v1/team"),
  createTeamIdentity: (name: string) => request<TeamIdentity>("POST", "/v1/team/identity", { name }),
  createSpace: (path: string, name: string) =>
    request<{ id: string; name: string; path: string; member_id: string }>("POST", "/v1/team/spaces", { path, name }),
  joinSpace: (path: string) => request<{ id: string; name: string; path: string; member_id: string }>("POST", "/v1/team/spaces/join", { path }),
  teamMembers: (space?: string) => request<TeamMembers>("GET", `/v1/team/members${qs({ space })}`),
  pinMember: (id: string, space?: string) => request<PinResult>("POST", `/v1/team/members/${enc(id)}/pin`, space ? { space } : {}),
  unpinMember: (id: string, space?: string) => request<UnpinResult>("POST", `/v1/team/members/${enc(id)}/unpin`, space ? { space } : {}),
  teamPreview: (body: ShareBody) => request<SharePreview>("POST", "/v1/team/preview", body),
  teamShare: (body: ShareBody & { confirm: string }) => request<ShareResult>("POST", "/v1/team/share", body),
  teamShared: (space?: string) => request<{ items: SharedItem[] }>("GET", `/v1/team/shared${qs({ space })}`),
  withdrawShared: (id: string) => request<WithdrawResult>("POST", `/v1/team/shared/${enc(id)}/withdraw`, {}),
  teamScan: (space?: string) => request<ScanReport>("POST", "/v1/team/scan", space ? { space } : {}),
  lastTeamScan: () => request<{ scan: ScanReport | null }>("GET", "/v1/team/scan"),
  teamLibrary: (p: { kind?: string; author?: string; q?: string; space?: string } = {}) =>
    request<TeamLibrary>("GET", `/v1/team/library${qs(p)}`),
  teamItem: (id: string) => request<LibraryItemFull>("GET", `/v1/team/library/${enc(id)}`),
  keepTeamSkill: (id: string, keep: boolean) => request<{ id: string; kept: string | null }>("POST", `/v1/team/library/${enc(id)}/keep`, { keep }),
  workflowMatches: (wid: string) =>
    request<{ workflow: { id: string; title: string }; items: (LibraryItem & { overlap: number })[] }>(
      "GET",
      `/v1/team/workflows/${enc(wid)}/matches`,
    ),
  teamCompare: (wid: string, itemId: string) => request<TeamCompare>("GET", `/v1/team/compare${qs({ workflow: wid, item: itemId })}`),
  startSuggestions: (wid: string, itemId: string) =>
    request<StartSuggestResult>("POST", "/v1/team/suggest", { workflow_id: wid, item_id: itemId }),
  teamSuggestions: (wid: string, itemId: string) =>
    request<TeamSuggestions>("GET", `/v1/team/suggestions${qs({ workflow: wid, item: itemId })}`),
  adoptSuggestion: (id: string) => request<AdoptResult>("POST", `/v1/team/suggestions/${enc(id)}/adopt`, {}),
  dismissSuggestion: (id: string) => request<{ dismissed: string }>("POST", `/v1/team/suggestions/${enc(id)}/dismiss`, {}),
  // Sandbox only (memoryd dev)
  demoTeamSuggest: (wid?: string, itemId?: string) =>
    request<StartSuggestResult>("POST", "/v1/demo/team/suggest", { workflow_id: wid, item_id: itemId }),
  demoTeamPublish: () => request<DemoPublishResult>("POST", "/v1/demo/team/publish", {}),
  demoTeamWithdraw: (itemId?: string) =>
    request<{ member: string; item_id: string }>("POST", "/v1/demo/team/withdraw", itemId ? { item_id: itemId } : {}),
}
