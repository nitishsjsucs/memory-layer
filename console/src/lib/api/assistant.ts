// The owner's assistant (docs/control-api.md, "The owner's assistant"): its switch and disclosure, conversations, one
// turn at a time, what each turn read, and the proposals it makes about a workflow. memoryd announces every change with
// an `assistant` event carrying only the conversation's id; the panel then reads the conversation here.
import { enc, request } from "./transport"
import type { Sample } from "./demo"
import type { Receipt } from "./receipts"

/** Why the assistant cannot answer now; null when it can. */
export type AssistantBlock = "not_loaded" | "off" | "no_claude" | "no_grant" | "paused" | "busy"

export interface AssistantDisclosure {
  /** Sent back with "switch on": the owner read this version. */
  version: number
  /** The model's display name. */
  model: string
  /** How many earlier messages each turn carries. */
  history: number
  /** The most characters the open page adds. */
  page_chars: number
  /** The assistant's access, in the policy's words. */
  scope: string[]
  /** Where conversations are kept. */
  store: string
  sees_unreviewed: boolean
  timeout_s: number
}

export interface AssistantStatus {
  loaded: boolean
  on: boolean
  can_ask: boolean
  why_not: string | null
  code: AssistantBlock | null
  /** The turn being answered, if any (in any conversation). */
  running: { chat_id: string; turn_id: string; stopping: boolean } | null
  /** Another routine holding the one model slot, by name. */
  busy?: string | null
  paused?: boolean
  model?: string
  default_model?: string
  models?: Record<string, string>
  disclosure?: AssistantDisclosure
}

/** What the console sends about the page it shows: identifiers only. memoryd builds the context from these. */
export interface AssistantPage {
  screen: string
  workflow_id?: string
  ref?: string
  day?: string
  agent_id?: string
  receipt_seq?: number
  q?: string
  tab?: string
}

export interface AssistantProposal {
  id: string
  workflow_id: string
  workflow_revision: number | null
  /** Appended to the workflow's notes as "User feedback: …" on Apply. */
  learning: string
  /** New text for these fields, applied as the owner's own edit. */
  changes: Partial<Record<"title" | "description" | "trigger" | "outcome", string>>
  state: "proposed" | "applied" | "dismissed"
  proposed_at: string
  decided_at?: string
}

export interface TurnCost {
  duration_ms?: number | null
  turns?: number | null
  input_tokens?: number | null
  output_tokens?: number | null
  usd?: number | null
}

export type TurnState = "running" | "finished" | "stopped" | "failed" | "timed_out" | "interrupted" | "removed"

export interface AssistantTurn {
  id: string
  asked_at: string
  finished_at?: string
  state: TurnState
  question?: string
  answer?: string
  where?: AssistantPage
  model?: string
  cost?: TurnCost | null
  error?: string | null
  receipts: number[]
  read?: { moments: number; receipts: number }
  refs?: { ref: string; ts: string | null; page?: boolean }[]
  proposal?: AssistantProposal
  page_note?: string
  opening?: boolean
  /** Only while running: the tool call in progress, and whether Stop was pressed. */
  doing?: string | null
  stopping?: boolean
  /** A removed turn keeps only its shape and says why. */
  removed?: { reason: string; why: string; at: string }
  /** Sandbox only: a sample turn (memoryd/assistant/sample.py), its answer written by hand; how its fixture was made. */
  sample?: Sample | null
}

export interface AssistantChat {
  id: string
  title: string
  mode: "chat" | "feedback"
  workflow_id?: string
  created_at: string
  updated_at: string
  turns: AssistantTurn[]
}

export interface AssistantChatSummary {
  id: string
  title: string
  mode: "chat" | "feedback"
  workflow_id: string | null
  created_at: string
  updated_at: string
  turns: number
  running: boolean
}

export interface TurnReceipts {
  turn_id: string
  chat_id: string
  read: { moments: number; receipts: number } | null
  receipts: (Receipt & { chat_id?: string; turn_id?: string })[]
}

export const assistantApi = {
  assistant: () => request<AssistantStatus>("GET", "/v1/assistant"),
  setAssistant: (body: { on?: boolean; model?: string; disclosure?: number }) =>
    request<AssistantStatus>("POST", "/v1/assistant/settings", body),
  assistantChats: () => request<{ chats: AssistantChatSummary[] }>("GET", "/v1/assistant/chats"),
  assistantChat: (id: string) => request<AssistantChat>("GET", `/v1/assistant/chats/${enc(id)}`),
  deleteAssistantChat: (id: string) => request<{ deleted: string }>("DELETE", `/v1/assistant/chats/${enc(id)}`),
  deleteAssistantChats: () => request<{ deleted: number }>("DELETE", "/v1/assistant/chats"),
  /** Starts one turn and answers at once with its ids; a new feedback conversation names its workflow and no question. */
  askAssistant: (body: { question?: string; page: AssistantPage; chat_id?: string; feedback_workflow_id?: string }) =>
    request<{ chat_id: string; turn_id: string }>("POST", "/v1/assistant/ask", body),
  stopAssistant: () => request<{ stopping: boolean }>("POST", "/v1/assistant/stop"),
  assistantTurnReceipts: (turnId: string) => request<TurnReceipts>("GET", `/v1/assistant/turns/${enc(turnId)}/receipts`),
  applyAssistantProposal: (id: string) =>
    request<{ proposal: AssistantProposal; workflow_id: string }>("POST", `/v1/assistant/proposals/${enc(id)}/apply`),
  dismissAssistantProposal: (id: string) =>
    request<{ proposal: AssistantProposal }>("POST", `/v1/assistant/proposals/${enc(id)}/dismiss`),
  /** Sandbox only: the sample turn (a scripted run with real reads through the gate, an answer written by hand). */
  demoAssistantAsk: (page: AssistantPage) =>
    request<{ chat_id: string; turn_id: string; sample: Sample }>("POST", "/v1/demo/assistant/ask", { page }),
}
