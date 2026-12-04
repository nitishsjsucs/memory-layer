// Consent requests: pending, history, approve, deny, revoke, preview.
import { enc, qs, request } from "./transport"
import type { LensResult } from "./memory"

export type ConsentStatus = "pending" | "approved" | "denied" | "expired" | "revoked" | "used"
export type ConsentDuration = "once" | "1h" | "today" | "7d"

export interface Consent {
  id: string
  client_id: string
  agent_name: string
  purpose: string
  purpose_description: string
  status: ConsentStatus
  requested_at: string
  request_expires_at: string | null
  requests: number
  decided_at: string | null
  duration: ConsentDuration | null
  expires_at: string | null
  uses_left: number | null
  scope: string[]
  /** The agent's own one-line reason (untrusted text, shown as a quote). */
  reason?: string | null
}

function normConsent(c: Consent): Consent {
  return { ...c, scope: c.scope ?? [], requests: c.requests ?? 1 }
}

export const consentApi = {
  consent: (status: "pending" | "all" = "pending") =>
    request<{ consent: Consent[] }>("GET", `/v1/consent${qs({ status })}`).then((d) => ({
      consent: (d.consent ?? []).map(normConsent),
    })),
  approveConsent: (id: string, duration: ConsentDuration) =>
    request<Consent>("POST", `/v1/consent/${enc(id)}/approve`, { duration }),
  denyConsent: (id: string) => request<Consent>("POST", `/v1/consent/${enc(id)}/deny`),
  revokeConsent: (id: string) => request<Consent>("POST", `/v1/consent/${enc(id)}/revoke`),
  previewConsent: (id: string, q?: string) => request<LensResult>("GET", `/v1/consent/${enc(id)}/preview${qs({ q })}`),
}
