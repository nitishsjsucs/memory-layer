// What happened to a workflow, in words: whether it is shared, why a review was reset, what Forget, an exclusion or
// retention took from it. One place, so Home, the list and the workflow page say the same thing.
import type { ReviewReset, Sharing, TextRemoved, WorkflowMarkers } from "@/lib/api"
import { fmtWhenDay } from "@/lib/format"

/**
 * "Shared with your agents" or why not. Each agent still gets only what its own access covers. `reset`: why a review
 * was taken away (memoryd's reviewReset), so a workflow the owner did review says it needs review again, and why.
 */
export function sharingText(
  s: Sharing | undefined | null,
  reset?: ReviewReset | null,
): { shared: boolean; label: string; why: string } | null {
  if (!s) return null
  if (s.shared) return { shared: true, label: "Shared with your agents", why: "Agents you allow to read workflows can get it, each only within its own access." }
  if (s.reason === "archived") return { shared: false, label: "Not shared: archived", why: "Archived workflows are never given to an agent." }
  if (s.reason === "needs_edits")
    return { shared: false, label: "Not shared: you marked it needs edits", why: "It is shared only after you mark it reviewed." }
  if (reset?.reason === "changed")
    return {
      shared: false,
      label: "Not shared: needs your review again",
      why: "The workflow agents changed what it says after you reviewed it. It is shared again once you mark it reviewed.",
    }
  if (reset?.reason === "evidence_deleted")
    return {
      shared: false,
      label: "Not shared: needs your review again",
      why: "Memory it cited was deleted after you reviewed it. It is shared again once you mark it reviewed.",
    }
  return { shared: false, label: "Not shared: you have not reviewed it yet", why: "No agent gets a workflow until you read it and mark it reviewed." }
}

/** A workflow-level field, as a person would name it. */
const FIELD: Record<string, string> = {
  title: "the title",
  description: "the summary",
  trigger: "“Starts when”",
  outcome: "“Ends with”",
  variations: "the variations",
  handoffs: "the handoffs",
  openQuestions: "the agents' open questions",
  limitations: "the agents' notes on limits",
  bottlenecks: "where it slows down",
  people: "the people involved",
  teams: "the teams involved",
  timing: "the timing notes",
  variables: "your variables' example values",
  variableSuggestions: "the agents' suggested variables",
  userCorrection: "your notes and answers",
  reviewNote: "your review note",
}

/** A step's field: `{n}` is the step's number. */
const STEP_FIELD: Record<string, string> = {
  name: "the name of step {n}",
  description: "the description of step {n}",
  openQuestions: "the agents' questions on step {n}",
  procedure: "the details of step {n}",
  timing: "the timing notes for step {n}",
}

/**
 * A field path as a person would name it: "stages[1].procedure" → "the details of step 2", "stages[1].procedure[0]" →
 * "detail 1 of step 2", "variables[0].description" → "the description of variable 1". Paths only: memoryd never
 * says what the text was.
 */
export function fieldLabel(path: string): string {
  let m = /^stages\[(\d+)\]\.procedure\[(\d+)\]$/.exec(path)
  if (m) return `detail ${Number(m[2]) + 1} of step ${Number(m[1]) + 1}`
  m = /^stages\[(\d+)\]\.(\w+)$/.exec(path)
  if (m) return (STEP_FIELD[m[2]] ?? `step {n}'s ${m[2]}`).replace("{n}", String(Number(m[1]) + 1))
  m = /^variables\[(\d+)\]\.(name|description)$/.exec(path)
  if (m) return `the ${m[2]} of variable ${Number(m[1]) + 1}`
  return FIELD[path] ?? path
}

/** "a, b and c" */
export function listText(items: string[]): string {
  return items.length <= 1 ? (items[0] ?? "") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`
}

/** The renamed fields as what they became: "the title is now “Untitled workflow”", "step 3 is now named “Step 3”". */
export function renamedLabel(path: string): string {
  const m = /^stages\[(\d+)\]\.name$/.exec(path)
  if (m) return `step ${Number(m[1]) + 1} is now named “Step ${Number(m[1]) + 1}”`
  return path === "title" ? "the title is now “Untitled workflow”" : `${fieldLabel(path)} was replaced`
}

const why = (t: TextRemoved) => (t.reason === "excluded" ? "an app or site you excluded" : "a time you forgot")

/** One sentence each for what removed evidence did to a workflow (empty when nothing did). */
export function markerLines(w: WorkflowMarkers): string[] {
  const out: string[] = []
  const rr = w.reviewReset
  if (rr?.reason === "evidence_deleted") out.push("Memory it cited was deleted after your review, so it is not reviewed or shared until you look again.")
  if (w.evidenceDeleted)
    out.push(`${w.evidenceDeleted.count} cited ${w.evidenceDeleted.count === 1 ? "moment was" : "moments were"} deleted by Forget or an exclusion (${fmtWhenDay(w.evidenceDeleted.at)}).`)
  if (w.evidenceExpired)
    out.push(`${w.evidenceExpired.count} cited ${w.evidenceExpired.count === 1 ? "moment" : "moments"} expired under your retention setting (${fmtWhenDay(w.evidenceExpired.at)}): the quotes are gone, the steps stay.`)
  const t = w.textRemoved
  if (t) {
    if (t.renamed.length) out.push(`A name repeated a detail found only in ${why(t)}, so ${listText(t.renamed.map(renamedLabel))}.`)
    if (t.fields.length) out.push(`Text that repeated details found only in ${why(t)} was removed from ${listText(t.fields.map(fieldLabel))}.`)
  }
  return out
}

/**
 * Why the agents' prose may be out of date, or null when it is not: memoryd set needsWorkflowReview (evidence was
 * deleted, or the owner left notes) and the workflow agents have not rewritten the workflow since. Fields the owner
 * edited are the owner's and never marked.
 */
export function staleProse(w: WorkflowMarkers & { needsWorkflowReview?: boolean; userCorrection?: string | null }): string | null {
  if (!w.needsWorkflowReview) return null
  if (w.textRemoved || w.evidenceDeleted || w.reviewReset?.reason === "evidence_deleted")
    return "Written before memory it cited was deleted. The workflow agents rewrite it from what remains on their next update."
  if (w.userCorrection) return "Written before your notes. The workflow agents rewrite it with them on their next update."
  return "The workflow agents have been asked to rewrite this and have not yet."
}

/** Beside prose the agents have not rewritten yet: a few words on screen, the reason on hover and for screen readers. */
export const STALE_TAG = "not yet rewritten"
