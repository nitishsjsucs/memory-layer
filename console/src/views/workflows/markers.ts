// What happened to a workflow, in words: whether it is shared, why a review was reset, what Forget, an exclusion or
// retention took from it. One place, so Home, the list and the workflow page say the same thing.
import type { Sharing, TextRemoved, WorkflowMarkers } from "@/lib/api"
import { fmtWhenDay } from "@/lib/format"

/** "Shared with your agents" or why not. Each agent still gets only what its own access covers. */
export function sharingText(s: Sharing | undefined | null): { shared: boolean; label: string; why: string } | null {
  if (!s) return null
  if (s.shared) return { shared: true, label: "Shared with your agents", why: "Agents you allow to read workflows can get it, each only within its own access." }
  if (s.reason === "archived") return { shared: false, label: "Not shared: archived", why: "Archived workflows are never given to an agent." }
  if (s.reason === "needs_edits")
    return { shared: false, label: "Not shared: you marked it needs edits", why: "It is shared only after you mark it reviewed." }
  return { shared: false, label: "Not shared: you have not reviewed it yet", why: "No agent gets a workflow until you read it and mark it reviewed." }
}

const FIELD: Record<string, string> = {
  title: "the title",
  description: "the summary",
  trigger: "“Starts when”",
  outcome: "“Ends with”",
  variations: "the variations",
  handoffs: "the handoffs",
  openQuestions: "the agents' questions",
  limitations: "the agents' notes on limits",
  bottlenecks: "where it slows down",
  people: "the people involved",
  teams: "the teams involved",
  timing: "the timing notes",
  name: "name",
  procedure: "details",
}

/** "stages[1].procedure" → "step 2's details". Field paths only: memoryd never says what the text was. */
export function fieldLabel(path: string): string {
  const m = /^stages\[(\d+)\]\.(\w+)$/.exec(path)
  if (m) return `step ${Number(m[1]) + 1}'s ${FIELD[m[2]] ?? m[2]}`
  return FIELD[path] ?? path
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
    if (t.renamed.length) out.push(`A name repeated a detail found only in ${why(t)}, so ${t.renamed.map(renamedLabel).join(" and ")}.`)
    if (t.fields.length) out.push(`Text that repeated details found only in ${why(t)} was removed from ${t.fields.map(fieldLabel).join(", ")}.`)
  }
  return out
}
