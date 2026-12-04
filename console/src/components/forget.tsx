// Forget a time range: a preview of what goes (read-only, GET /v1/forget/preview), a confirmation, then what went.
// The top bar's quick choices and a range chosen on the Memory timeline both end here.
import { useState } from "react"
import { CircleAlert, Loader2 } from "lucide-react"
import { api, toApiError, type ForgetPreview, type ForgetResult, type OwnerWords } from "@/lib/api"
import { errorText, refreshAppData } from "@/lib/app-data"
import { dayKey, fmtNumber, fmtWhenDay, SOURCE_LABEL } from "@/lib/format"
import { href, useAsync } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { fieldLabel, listText } from "@/views/workflows/markers"
import { ErrorBlock, LoadingRows } from "./states"

/** What to forget: an exact range, or "the last N minutes" counted back from when the owner presses Forget. */
export type ForgetTarget = { from: string; to: string } | { lastMinutes: number; label: string }

const plural = (n: number, one: string, many = `${one}s`) => `${fmtNumber(n)} ${n === 1 ? one : many}`

/** "40 frames, 3 audio transcriptions" from memoryd's `{frames_deleted: 40, …}`. */
function countsText(c: Record<string, unknown>): string {
  const parts: string[] = []
  for (const [k, v] of Object.entries(c)) {
    const label = k.replace(/_deleted$|_removed$/, "").replace(/_/g, " ")
    if (typeof v === "number") {
      if (v) parts.push(`${fmtNumber(v)} ${label}`)
    } else if (v && typeof v === "object") {
      const inner = countsText(v as Record<string, unknown>)
      if (inner) parts.push(`${label}: ${inner}`)
    }
  }
  return parts.join(", ")
}

/** What a Forget removed, store by store. */
export function forgetSummary(r: ForgetResult): { title: string; lines: string[]; problems: string[] } {
  const lines: string[] = []
  const problems: string[] = []
  const src = Object.entries(r.index.by_source ?? {})
    .filter(([, n]) => n)
    .map(([s, n]) => `${fmtNumber(n as number)} ${SOURCE_LABEL[s as keyof typeof SOURCE_LABEL]?.toLowerCase() ?? s}`)
  lines.push(`Memory Layer's index: ${plural(r.index.moments, "moment")}${src.length ? ` (${src.join(", ")})` : ""}.`)
  if (r.capture) lines.push(`Capture service: ${countsText(r.capture) || "nothing to delete"}.`)
  if (r.capture_error) problems.push(`The capture service kept its copy (${r.capture_error}). Memory Layer will still never re-import it.`)
  const wf = r.index.workflow_citations
  if (wf) {
    const w: string[] = []
    if (wf.workflows) w.push(`quotes and evidence removed from ${plural(wf.workflows, "workflow")}`)
    if (wf.drafts) w.push(`${plural(wf.drafts, "agent draft or note", "agent drafts or notes")} emptied`)
    if (wf.skill_drafts) w.push(`${plural(wf.skill_drafts, "skill draft or guide", "skill drafts or guides")} deleted`)
    if (wf.agent_log) w.push("the agents' last-run log cleared")
    if (w.length) lines.push(`Workflows: ${w.join(", ")}.`)
  }
  for (const [name, c] of Object.entries(r.stores ?? {})) {
    const t = c && typeof c === "object" ? countsText(c as Record<string, unknown>) : typeof c === "number" ? String(c) : ""
    if (t) lines.push(`${name.replace(/_/g, " ")}: ${t}.`)
  }
  for (const [name, msg] of Object.entries(r.errors ?? {})) problems.push(`${name.replace(/_/g, " ")} failed: ${msg}`)
  return { title: `Forgot ${plural(r.index.moments, "moment")}`, lines, problems }
}

function targetLabel(t: ForgetTarget): string {
  return "lastMinutes" in t ? t.label : `${fmtWhenDay(t.from)} to ${fmtWhenDay(t.to)}`
}

export function ForgetDialog({ target, onOpenChange }: { target: ForgetTarget | null; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={!!target} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-[600px]">
        {target && <ForgetBody key={JSON.stringify(target)} target={target} onClose={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}

function ForgetBody({ target, onClose }: { target: ForgetTarget; onClose: () => void }) {
  const preview = useAsync(() => api.forgetPreview(target), [JSON.stringify(target)])
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [result, setResult] = useState<ForgetResult | null>(null)
  const p = preview.data

  const run = async () => {
    if (!p) return
    setBusy(true)
    setErr(null)
    try {
      // "The last N minutes": from the previewed start to the moment Forget is pressed, so nothing newer escapes it.
      const to = "lastMinutes" in target ? new Date().toISOString() : target.to
      setResult(await api.forgetRange(p.from, to))
    } catch (e) {
      setErr(errorText(toApiError(e)))
    } finally {
      setBusy(false)
      refreshAppData()
    }
  }

  if (result) return <ForgetDone r={result} onClose={onClose} />

  return (
    <>
      <DialogHeader>
        <DialogTitle>Forget {targetLabel(target)}?</DialogTitle>
        <DialogDescription>
          {p ? (
            <>
              From {fmtWhenDay(p.from)} to {"lastMinutes" in target ? "the moment you press Forget" : fmtWhenDay(p.to)}. Deleted
              for good: this cannot be undone.
            </>
          ) : (
            "Deleted for good: this cannot be undone."
          )}
        </DialogDescription>
      </DialogHeader>

      {!p && preview.error ? (
        <ErrorBlock title="The preview could not be computed" error={preview.error} onRetry={preview.reload} className="py-4" />
      ) : !p ? (
        <LoadingRows rows={3} label="Working out what this would remove" />
      ) : (
        <PreviewList p={p} />
      )}

      <div className="space-y-1.5 text-[13px] text-muted-foreground">
        <p className="font-medium text-foreground">Forget also removes, every time:</p>
        <ul className="list-disc space-y-0.5 pl-5">
          <li>the capture service's recordings for that time: screenshots, audio and their text</li>
          <li>quotes and evidence from that time in your workflows, and in their earlier versions</li>
          <li>
            text the workflow agents wrote that repeats a detail found only in that time. Which words go depends on what the
            rest of your memory still holds, so the preview cannot list them.
          </li>
          <li>the workflow agents' drafts that cite it, and their notes that could cover it</li>
          <li>skill drafts and guides built from the workflows it changes, and the content of the agents' last-run log</li>
        </ul>
        <p className="text-foreground">
          Forget leaves the words you typed yourself as they are: your edits to a workflow, its notes and your answers, your
          profile, an automation prompt you edited, and assistant proposals you applied. If any of them mentions a detail from
          this time, the next step shows where, so you can remove it by hand.
        </p>
        <p>
          Workflows that cited this time stop being shared with your agents until you review them again. Skills you already
          installed into an agent's folder are your files and are not touched. Memory Layer never re-imports this time, and a
          receipt records the range and the counts, none of the content.
        </p>
      </div>

      {err && (
        <p role="alert" className="text-[13px] text-bad-fg">
          Forget failed: {err}
        </p>
      )}
      <DialogFooter>
        <Button variant="outline" size="sm" onClick={onClose}>
          Keep it
        </Button>
        <Button variant="destructive" size="sm" disabled={!p || busy} onClick={() => void run()}>
          {busy && <Loader2 className="animate-spin" />}
          {p && p.moments ? `Forget ${plural(p.moments, "moment")}` : "Forget"}
        </Button>
      </DialogFooter>
    </>
  )
}

function PreviewList({ p }: { p: ForgetPreview }) {
  const src = Object.entries(p.by_source)
    .filter(([, n]) => n)
    .map(([s, n]) => `${fmtNumber(n as number)} ${SOURCE_LABEL[s as keyof typeof SOURCE_LABEL].toLowerCase()}`)
  return (
    <div className="space-y-2.5 rounded-lg border bg-muted/30 px-3.5 py-3 text-[13px]">
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">What this range holds now</p>
      <p>
        <b className="font-semibold">{plural(p.moments, "moment")}</b> in Memory Layer's index
        {src.length ? ` (${src.join(", ")})` : ""}
        {p.first && p.last ? `, from ${fmtWhenDay(p.first)} to ${fmtWhenDay(p.last)}` : ""}.
      </p>
      {p.workflows.length > 0 ? (
        <div className="space-y-1">
          <p>
            {plural(p.workflows.length, "workflow")} {p.workflows.length === 1 ? "cites" : "cite"} this time:
          </p>
          <ul className="space-y-1">
            {p.workflows.map((w) => (
              <li key={w.id} className="rounded-md border bg-card px-2.5 py-1.5">
                <a href={href("/workflows", { wf: w.id })} className="item-link font-medium">
                  {w.title || "Untitled workflow"}
                </a>
                <span className="text-muted-foreground">
                  {" "}
                  · {plural(w.moments, "cited moment")} {w.moments === 1 ? "goes" : "go"}
                  {w.deleted
                    ? ". Nothing it cites is left, so it is deleted with its versions."
                    : w.shared
                      ? ". Shared now; it stops being shared until you review it again."
                      : w.archived
                        ? ". Archived, not shared."
                        : ". Not shared now."}
                  {w.skill || w.guide ? ` Its ${[w.skill && "skill draft", w.guide && "guide"].filter(Boolean).join(" and ")} is deleted.` : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p>No workflow cites this time.</p>
      )}
      {p.agent_drafts > 0 && (
        <p>
          {plural(p.agent_drafts, "workflow agent draft")} that {p.agent_drafts === 1 ? "cites this time is" : "cite this time are"} emptied.
        </p>
      )}
      {p.stars > 0 && <p>{plural(p.stars, "starred session")} in this time {p.stars === 1 ? "is" : "are"} removed.</p>}
      {/* skill learning: drafts that quote this time are deleted (installed copies are the owner's files) */}
      {p.skills && p.skills.length > 0 && (
        <p>
          {plural(p.skills.length, "learned skill draft")} {p.skills.length === 1 ? "quotes" : "quote"} this time and{" "}
          {p.skills.length === 1 ? "is" : "are"} deleted: {p.skills.map((x) => x.name).join(", ")}.
        </p>
      )}
      {/* team spaces: a shared copy that cites this time is withdrawn from the space (teammates' copies go on their next scan) */}
      {p.team && p.team.length > 0 && (
        <div className="space-y-1">
          <p>
            {plural(p.team.length, "item you shared", "items you shared")} with your team {p.team.length === 1 ? "is" : "are"} withdrawn:
          </p>
          <ul className="space-y-1">
            {p.team.map((t) => (
              <li key={t.id} className="rounded-md border bg-card px-2.5 py-1.5">
                <span className="font-medium">{t.title || `A shared ${t.kind}`}</span>
                <span className="text-muted-foreground">
                  {" "}
                  · {t.kind} in {t.space}. Teammates' copies are deleted on their next scan.
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      {p.agents_running && (
        <p className="flex items-start gap-1.5 text-warn-fg">
          <CircleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          The workflow agents are running. Their update is stopped first; you can resume it.
        </p>
      )}
    </div>
  )
}

function ForgetDone({ r, onClose }: { r: ForgetResult; onClose: () => void }) {
  const { title, lines, problems } = forgetSummary(r)
  return (
    <>
      <DialogHeader>
        <DialogTitle>{problems.length ? `${title}, but not everything could be deleted` : title}</DialogTitle>
        <DialogDescription>
          From {fmtWhenDay(r.from)} to {fmtWhenDay(r.to)}.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-1.5 text-[13px]" role="status">
        {problems.map((l) => (
          <p key={l} className="text-bad-fg">
            {l}
          </p>
        ))}
        {lines.map((l) => (
          <p key={l}>{l}</p>
        ))}
        <p className="text-muted-foreground">
          <a href={href("/receipts", { seq: String(r.receipt_id) })} className="item-link underline" onClick={onClose}>
            Receipt #{r.receipt_id}
          </a>{" "}
          records the range and these counts.
        </p>
      </div>
      {r.owner_words && r.owner_words.length > 0 && <OwnerWordsList items={r.owner_words} onClose={onClose} />}
      <DialogFooter>
        <Button size="sm" onClick={onClose}>
          Done
        </Button>
      </DialogFooter>
    </>
  )
}

/** Where an owner-words place is, as a link and a few words. */
function ownerPlace(o: OwnerWords): { href: string; label: string; what: string } {
  if (o.where === "profile") return { href: href("/workflows", { tab: "agents" }), label: "About your work", what: "your description of your work" }
  if (o.where === "star")
    return {
      href: href("/workflows", { tab: "day", day: o.at ? dayKey(new Date(o.at)) : null }),
      label: o.at ? `Starred session, ${fmtWhenDay(o.at)}` : "A starred session",
      what: "your note on it",
    }
  if (o.where === "automation") return { href: href("/automations"), label: o.title || "An automation", what: "the prompt you edited" }
  const own = o.field === "userCorrection" || o.field === "reviewNote" || o.field.startsWith("variables[")
  return { href: href("/workflows", { wf: o.id }), label: o.title || "Untitled workflow", what: own ? fieldLabel(o.field) : `your edit of ${fieldLabel(o.field)}` }
}

/** "now", "in saved version 3", "now and in saved versions 3 and 4". */
function whereText(o: OwnerWords): string {
  const v = o.versions.length ? `in saved ${o.versions.length === 1 ? "version" : "versions"} ${listText(o.versions.map(String))}` : ""
  return [o.current && o.where === "workflow" && v ? "now" : "", v].filter(Boolean).join(" and ")
}

/** After a Forget: the owner's own text that still mentions a detail only the forgotten time held. Shown, never changed. */
function OwnerWordsList({ items, onClose }: { items: OwnerWords[]; onClose: () => void }) {
  return (
    <section aria-labelledby="owner-words-title" className="space-y-1.5 rounded-lg border border-warn-bd bg-warn-bg/60 px-3.5 py-3 text-[13px]">
      <h3 id="owner-words-title" className="flex items-center gap-1.5 font-medium text-warn-fg">
        <CircleAlert className="size-3.5 shrink-0" aria-hidden />
        Your own words still mention this time
      </h3>
      <p className="text-muted-foreground">
        Forget left text you typed as it is. {items.length === 1 ? "This place still holds" : "These places still hold"} a detail
        found only in the time you forgot; open {items.length === 1 ? "it" : "each"} and remove the detail if you want it gone.
      </p>
      <ul className="space-y-1">
        {items.map((o) => {
          const p = ownerPlace(o)
          const where = whereText(o)
          return (
            <li key={`${o.where}:${o.id}:${o.field}`} className="rounded-md border bg-card px-2.5 py-1.5">
              <a href={p.href} className="item-link font-medium underline" onClick={onClose}>
                {p.label}
              </a>
              <span className="text-muted-foreground">
                {" "}
                · {p.what}
                {where ? ` ${where}` : ""} mentions{" "}
              </span>
              {o.details.map((d, i) => (
                <span key={d}>
                  {i > 0 && ", "}
                  <code className="rounded bg-muted px-1 font-mono text-xs">{d}</code>
                </span>
              ))}
            </li>
          )
        })}
      </ul>
      {items.some((o) => o.versions.length > 0) && (
        <p className="text-xs text-muted-foreground">
          Saved versions keep a workflow as it was. A workflow keeps its last 10; older ones are dropped as new ones are saved.
        </p>
      )}
    </section>
  )
}
