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

/** Whose a client is, as memoryd states it (memoryd/own_agents.py): an outside agent, or one of Memory Layer's own. */
export type ClientKind = "agent" | "memory_layer" | "owner"

export interface Agent {
  id: string
  name: string
  status: string // "active" | "revoked"
  /** memoryd's rule, never a list kept here: Memory Layer's own agents are left out of every count of "your agents". */
  kind: ClientKind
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

/** Memory Layer's own agents (its workflow agents, skill learner, automations, assistant and team agents). They are
 * clients like any agent, but each is managed on the screen of the feature it serves. */
export function isOwnAgent(a: Pick<Agent, "kind">): boolean {
  return a.kind === "memory_layer"
}

// memoryd leaves out fields that don't apply; fill them in once so views can rely on the shapes above.
function normAgent(a: Agent): Agent {
  return { ...a, kind: a.kind ?? "agent", grants: a.grants ?? [], temporary: a.temporary ?? [], last_request: a.last_request ?? null }
}

export interface AgentList {
  agents: Agent[]
  /** The id prefixes memoryd reserves for Memory Layer's own agents (memoryd/own_agents.py), never a copy kept here. */
  own_prefixes: string[]
}

export const agentsApi = {
  agents: () =>
    request<{ agents: Agent[]; own_prefixes?: string[] }>("GET", "/v1/agents").then(
      (d): AgentList => ({ agents: (d.agents ?? []).map(normAgent), own_prefixes: d.own_prefixes ?? [] }),
    ),
  connectAgent: (id: string, name: string) => request<ConnectResult>("POST", "/v1/agents", { id, name }),
  revokeAgent: (id: string) => request<{ revoked: boolean }>("DELETE", `/v1/agents/${enc(id)}`),
}
