/**
 * What each step of the guided demo needs before it runs, made true through the same Control API the console uses.
 *
 * Every chapter can be entered on its own from the chapter menu, so a step never assumes an earlier one ran: it calls
 * these, which do nothing when the sandbox is already in the state needed, and otherwise do the earlier step's action
 * and add a line saying so (a fact, shown in the step). Waits are bounded polls that fail with a clear message, never a
 * fixed sleep that hopes the sandbox kept up.
 */
import { api, type Consent, type ConsentDuration, type WorkflowSummary } from "@/lib/api"

export type Fact = { text: string; tone?: "ok" | "warn" | "bad" }

/** A step that cannot run, with what to do about it. Shown in the step, with Retry. */
export class TourError extends Error {}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

/** Polls `probe` until it returns a value (not null, undefined or false), or fails after `maxMs` naming `what`. */
export async function until<T>(what: string, probe: () => Promise<T | null | undefined | false>, maxMs = 30_000, everyMs = 500): Promise<T> {
  const t0 = Date.now()
  for (;;) {
    const v = await probe()
    if (v !== null && v !== undefined && v !== false) return v
    if (Date.now() - t0 > maxMs) throw new TourError(`${what} did not happen within ${Math.round(maxMs / 1000)} s. Press Retry, or reset the sandbox from the chapter menu.`)
    await sleep(everyMs)
  }
}

/** Memory resumed (a paused sandbox refuses every read the next step makes). */
export async function ensureResumed(facts: Fact[]): Promise<void> {
  const st = await api.status()
  if (!st.paused) return
  await api.resume()
  facts.push({ text: "Memory was paused, so the tour resumed it first.", tone: "warn" })
}

/**
 * Nothing holds the one slot Memory Layer's own agents share (a replay refuses to start while another run holds it):
 * the workflow agents' cycle, and any routine (the automations screen reports which one holds the slot).
 */
export async function routinesIdle(what = "The running agent to finish", maxMs = 240_000): Promise<void> {
  await until(what, async () => {
    const [wf, auto] = await Promise.all([api.workflowAgents(), api.automations()])
    return !wf.running && !auto.running
  }, maxMs, 750)
}

export type Catalog = { refund: WorkflowSummary; release: WorkflowSummary | null; all: WorkflowSummary[] }

const isRefund = (w: WorkflowSummary) => /refund/i.test(w.title)
const isRelease = (w: WorkflowSummary) => /release/i.test(w.title)

/** The catalog the workflow agents' recorded run builds. Replayed at full speed first when it is not there yet. */
export async function ensureCatalog(facts: Fact[]): Promise<Catalog> {
  let st = await api.workflowAgents()
  if (st.running) {
    st = await until("The workflow agents' run to finish", async () => {
      const s = await api.workflowAgents()
      return s.running ? null : s
    }, 240_000, 1000)
  }
  let list = (await api.workflows()).workflows
  if (!list.some(isRefund)) {
    await routinesIdle()
    await api.demoReplayWorkflows(0)
    await until("The workflow agents' replay to finish", async () => !(await api.workflowAgents()).running, 120_000, 750)
    list = (await api.workflows()).workflows
    facts.push({ text: "The tour first replayed the workflow agents' run at full speed (chapter 3), so there is a catalog to work on.", tone: "warn" })
  }
  const refund = list.find(isRefund)
  if (!refund) throw new TourError("The catalog has no refund workflow. Reset the sandbox from the chapter menu (Start over) and try again.")
  return { refund, release: list.find(isRelease) ?? null, all: list }
}

/** A workflow marked reviewed: by the presenter's press (R, or Reviewed), or by the tour on their behalf, saying so. */
export async function ensureReviewed(w: WorkflowSummary, facts: Fact[]): Promise<WorkflowSummary> {
  const now = (await api.workflows()).workflows.find((x) => x.id === w.id)
  if (!now) throw new TourError(`“${w.title}” is no longer in the catalog. Reset the sandbox from the chapter menu.`)
  if (now.reviewStatus === "reviewed") return now
  await api.editWorkflow(now.id, { expected_revision: now.revision, review_status: "reviewed" })
  facts.push({ text: `The tour marked “${now.title}” reviewed, as your press on Reviewed (R) would.`, tone: "warn" })
  return (await api.workflows()).workflows.find((x) => x.id === w.id) ?? now
}

const active = (c: Consent) =>
  c.status === "approved" && (!c.expires_at || Date.parse(c.expires_at) > Date.now()) && (c.uses_left == null || c.uses_left > 0)

/** The approved consent of `agent` for `purpose`, if one is in force now. */
export async function activeConsent(agent: string, purpose: string): Promise<Consent | null> {
  const all = (await api.consent("all")).consent
  return all.find((c) => c.client_id === agent && c.purpose === purpose && active(c)) ?? null
}

/**
 * `agent` holds `purpose` now: an approval in force is kept; a pending request (the presenter may not have pressed
 * Allow yet) or a new one is approved for `duration`, and a line says the tour did it.
 */
export async function ensureConsent(agent: string, agentName: string, purpose: string, duration: ConsentDuration, reason: string, facts: Fact[]): Promise<Consent> {
  const held = await activeConsent(agent, purpose)
  if (held) return held
  const all = (await api.consent("all")).consent
  let id = all.find((c) => c.client_id === agent && c.purpose === purpose && c.status === "pending")?.id
  if (!id) {
    const r = await api.demoAgent(agent, "request_access", { purpose, reason })
    if (r.result.decision === "allow") return (await activeConsent(agent, purpose)) as Consent
    if (r.result.reason === "consent_denied")
      throw new TourError(`${agentName}'s request for this was denied in the last hour, and a denial holds for an hour. Reset the sandbox from the chapter menu to run this again.`)
    id = r.result.consent_id
    if (!id) throw new TourError(`${agentName} could not file a request: ${r.result.message ?? r.result.reason}`)
  }
  const c = await api.approveConsent(id, duration)
  facts.push({ text: `The tour approved ${agentName}'s request ${duration === "once" ? "once" : duration === "1h" ? "for 1 hour" : `for ${duration}`}, as your press on its card would.`, tone: "warn" })
  return c
}

/** The refund workflow is shared with the sample team (preview first, then share with the preview's confirm token). */
export async function ensureShared(refund: WorkflowSummary, facts: Fact[]): Promise<{ itemId: string; shared: boolean }> {
  const mine = (await api.teamShared()).items.find((i) => i.source?.kind === "workflow" && i.source.id === refund.id)
  if (mine) return { itemId: mine.id, shared: false }
  await ensureReviewed(refund, facts)
  const pv = await api.teamPreview({ source: { kind: "workflow", id: refund.id } })
  const out = await api.teamShare({ source: { kind: "workflow", id: refund.id }, confirm: pv.confirm })
  facts.push({ text: `The tour shared “${refund.title}” with your team first (chapter 14), as your press on Share would.`, tone: "warn" })
  return { itemId: out.item_id, shared: true }
}

/** The sample project's id ("Refunds policy"), from the Projects screen's own list. */
export async function sampleProject(): Promise<string> {
  const o = await api.projects()
  const p = o.projects.find((x) => /refunds policy/i.test(x.name)) ?? o.projects[0]
  if (!p) throw new TourError("The sample project is missing. Reset the sandbox from the chapter menu.")
  return p.id
}

/** The search the owner's Memory screen runs, for the moments that mention `q` (any day memory holds). */
export async function momentsMentioning(q: string) {
  return (await api.search({ q, limit: 50 })).results
}
