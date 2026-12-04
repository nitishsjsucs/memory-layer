// The owner's policy (read-only in the console).
import { request } from "./transport"
import type { Source } from "./memory"

export interface Purpose {
  id: string
  description: string
  requestable: boolean
  /** Scope lines of the consent template (memoryd sends this; not in the contract text). */
  consent_scope?: string[] | null
}

export interface PolicyGrant {
  purpose: string
  description?: string
  sources: Source[]
  /** memoryd sends the string "any" when the grant has no app/site list. */
  apps: string[] | "any"
  sites: string[] | "any"
  lookback_hours: number
  fields: string[]
  max_items: number
  max_chars: number
  masked: string[]
  scope: string[]
}

export interface Policy {
  version: number
  sha256: string
  path: string
  purposes: Purpose[]
  grants: Record<string, PolicyGrant[]>
  ingest: {
    redact: string[]
    exclude: { apps: string[]; window_globs: string[]; url_domains: string[] }
  }
}

export const policyApi = {
  policy: () => request<Policy>("GET", "/v1/policy"),
}
