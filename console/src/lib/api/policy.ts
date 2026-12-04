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

/** While the file is invalid (`valid` false), the content is the last valid file's, for reference: none of it is in
 * force (empty when memoryd started locked). */
export interface Policy {
  valid?: boolean
  error?: string | null
  since?: string | null
  version: number | null
  sha256: string | null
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
