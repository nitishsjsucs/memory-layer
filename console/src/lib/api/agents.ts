// Outside agents: who is connected, their grants and temporary access.
import { enc, request } from "./transport"
import type { Decision } from "./receipts"

export interface TemporaryGrant {
  consent_id: string
  purpose: string
  expires_at: string | null
  uses_left: number | null
}

export interface LastRequest {
  seq: number
  ts: string
  decision: Decision
  purpose: string | null
  tool?: string
}

export interface Agent {
  id: string
  name: string
  status: string // "active" | "revoked"
  created_at: string
  grants: string[]
  temporary: TemporaryGrant[]
  last_request: LastRequest | null
}

export interface ConnectResult {
  id: string
  name: string
  token: string
  snippets: {
    claude_code: string
    cursor: unknown
    claude_desktop: unknown
  }
}

/** Memory Layer's own workflow agents. They are clients of memoryd like any agent, but the owner manages them on Workflows. */
export const WORKFLOW_AGENT_IDS: readonly string[] = ["workflow_discover", "workflow_deepen", "workflow_review", "workflow_maintain"]

export function isWorkflowAgent(id: string): boolean {
  return WORKFLOW_AGENT_IDS.includes(id)
}

// memoryd leaves out fields that don't apply; fill them in once so views can rely on the shapes above.
function normAgent(a: Agent): Agent {
  return { ...a, grants: a.grants ?? [], temporary: a.temporary ?? [], last_request: a.last_request ?? null }
}

export const agentsApi = {
  agents: () =>
    request<{ agents: Agent[] }>("GET", "/v1/agents").then((d) => ({ agents: (d.agents ?? []).map(normAgent) })),
  connectAgent: (id: string, name: string) => request<ConnectResult>("POST", "/v1/agents", { id, name }),
  revokeAgent: (id: string) => request<{ revoked: boolean }>("DELETE", `/v1/agents/${enc(id)}`),
}
