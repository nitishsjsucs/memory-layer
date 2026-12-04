// Receipts: one hash-chained record per release, and chain verification.
import { qs, request } from "./transport"

export type Decision = "allow" | "deny" | "pending" | "error"

/** A receipt after normalisation: memoryd omits the fields that don't apply (deny, pending, my_access). */
export interface Receipt {
  seq: number
  ts: string
  tool: string
  client_id: string
  purpose: string | null
  decision: Decision
  reason: string
  grant: string | null // "policy" | "consent:<id>"
  retrieval: string | null
  scope: { from: string | null; to: string | null } | null
  released: { ref: string; ts: string; chars: number }[]
  masked: Record<string, number>
  withheld: { count: number; by_reason: Record<string, number> }
  budget: { items: string; chars: string } | null
  latency_ms: number
  query_sha256: string | null
  policy_version: number | null
  policy_sha256: string | null
  prev_hash: string
  record_hash: string
  consent_id?: string
  /** Workflow tools: what the answer was derived from (the catalog revision, workflows, a day, verified references). */
  derived_from?: {
    moments?: number
    workflows?: number
    released?: number
    workflow?: string
    workflow_id?: string
    catalog_revision?: number
    verified_references?: number
    day?: string
  }
}

export interface VerifyResult {
  ok: boolean
  count: number
  first_bad_seq: number | null
  detail: string
  head: string | null
}

// memoryd leaves out fields that don't apply (a denied receipt has no budget, masked or withheld).
// Fill them in once here so views can rely on the shape above.
export function normReceipt(r: Partial<Receipt> & Pick<Receipt, "seq" | "ts" | "client_id" | "decision">): Receipt {
  return {
    tool: "search_memory",
    purpose: null,
    reason: "",
    grant: null,
    retrieval: null,
    scope: null,
    budget: null,
    latency_ms: 0,
    query_sha256: null,
    policy_version: null,
    policy_sha256: null,
    prev_hash: "",
    record_hash: "",
    ...r,
    released: r.released ?? [],
    masked: r.masked ?? {},
    withheld: { count: r.withheld?.count ?? 0, by_reason: r.withheld?.by_reason ?? {} },
  }
}

export const receiptsApi = {
  receipts: (p: { limit?: number; agent?: string; decision?: Decision } = {}) =>
    request<{ receipts: Receipt[] }>(
      "GET",
      `/v1/receipts${qs({ limit: p.limit ?? 100, agent: p.agent, decision: p.decision })}`,
    ).then((d) => ({ receipts: (d.receipts ?? []).map(normReceipt) })),
  verifyReceipts: () => request<VerifyResult>("GET", "/v1/receipts/verify"),
}
