// Typed client for memoryd's control API (docs/control-api.md): `import { api } from "@/lib/api"`.
//
// One module per domain, each with its types and endpoints; transport.ts does the HTTP.
//
// Naming rule:
// - Fields that come from memoryd, and request bodies and query parameters sent to it, keep memoryd's names exactly
//   (snake_case on most routes, camelCase inside the workflow catalog). Never rename them on the way in or out.
// - Everything the console invents is camelCase: endpoint functions (getters are nouns, `status()`; changes start with a
//   verb, `revokeAgent()`), their positional arguments, helpers, and any field the console adds.

import { agentsApi } from "./agents"
import { consentApi } from "./consent"
import { demoApi } from "./demo"
import { homeApi } from "./home"
import { memoryApi } from "./memory"
import { policyApi } from "./policy"
import { receiptsApi } from "./receipts"
import { skillsApi } from "./skills" // skill learning
import { statusApi } from "./status"
import { teamApi } from "./team"
import { projectsApi } from "./projects" // shared project context (the Projects screen)
import { workflowAgentsApi } from "./workflow-agents"
import { workflowsApi } from "./workflows"
import { automationsApi } from "./automations" // Automate my work

export const api = {
  ...statusApi,
  ...homeApi,
  ...memoryApi,
  ...agentsApi,
  ...policyApi,
  ...receiptsApi,
  ...consentApi,
  ...workflowsApi,
  ...workflowAgentsApi,
  ...skillsApi, // skill learning
  ...automationsApi, // Automate my work
  // Team (learning from each other)
  ...teamApi,
  ...projectsApi, // shared project context
  // Sandbox only (memoryd dev)
  ...demoApi,
}

export { ApiError, TRANSPORT, toApiError, type ErrorKind, type TransportKind } from "./transport"
export * from "./status"
export * from "./home"
export * from "./memory"
export * from "./agents"
export * from "./policy"
export * from "./receipts"
export * from "./consent"
export * from "./workflows"
export * from "./workflow-agents"
export * from "./demo"
export * from "./skills" // skill learning
export * from "./automations" // Automate my work
export * from "./assistant" // the owner's assistant panel (views/assistant/): assistantApi and its types
export * from "./team" // Team (learning from each other)
export * from "./projects" // shared project context (the Projects screen)
