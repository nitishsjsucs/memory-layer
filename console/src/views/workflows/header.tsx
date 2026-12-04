import { useState } from "react"
import { Archive, ArchiveRestore, ArrowRight, Check, CircleAlert, Clock, Download, Pencil, Repeat, Wand2 } from "lucide-react"
import { api, type CatalogWorkflow, type ReviewStatus, type Sharing, type WorkflowEdit } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhen } from "@/lib/format"
import { href } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Pill } from "@/components/bits"
import { GRADE, minutes, REVIEW } from "./labels"
import { markerLines, sharingText, staleProse } from "./markers"
import { StaleTag } from "./stale-tag"
import { VariableText } from "./variables"
import { ShareWithTeamButton } from "@/views/team/share-dialog" // Team (learning from each other)

type Fields = Pick<CatalogWorkflow, "title" | "description" | "trigger" | "outcome">

export function Header({ w, sharing, onChanged }: { w: CatalogWorkflow; sharing?: Sharing | null; onChanged: () => void }) {
  const { online } = useConnection()
  const [edit, setEdit] = useState<Fields | null>(null)
  const save = async (body: WorkflowEdit) => {
    const r = await runAction(() => api.editWorkflow(w.id, body))
    if (r) onChanged()
    return r
  }
  const exportMd = async () => {
    const r = await runAction(() => api.workflowMarkdown(w.id))
    if (!r) return
    const blob = new Blob([r.markdown], { type: "text/markdown" })
    const a = document.createElement("a")
    a.href = URL.createObjectURL(blob)
    a.download = `${w.title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}.md`
    a.click()
    URL.revokeObjectURL(a.href)
  }
  const edited = w.userEdits ?? {}
  const stale = staleProse(w) // the agents' prose may say what is no longer true: marked until they rewrite it
  const staleTag = (f: keyof Fields) => (stale && edited[f] !== true ? <StaleTag why={stale} /> : null)
  return (
    <section data-tour="workflow-header" aria-label="Summary" className="rounded-xl border bg-card p-4 shadow-xs">
      {edit ? (
        <form
          className="space-y-2"
          onSubmit={async (e) => {
            e.preventDefault()
            if (await save({ expected_revision: w.revision, ...edit })) setEdit(null)
          }}
        >
          <Input value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} aria-label="Title" className="h-8 text-[14px] font-semibold" />
          <Textarea
            value={edit.description}
            onChange={(e) => setEdit({ ...edit, description: e.target.value })}
            aria-label="Description"
            rows={2}
            className="text-[12.5px]"
          />
          <div className="grid grid-cols-1 gap-2 @xl/main:grid-cols-2">
            <label className="space-y-1 text-xs text-muted-foreground">
              Starts when
              <Input value={edit.trigger} onChange={(e) => setEdit({ ...edit, trigger: e.target.value })} className="h-8 text-[12.5px] text-foreground" />
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              Ends with
              <Input value={edit.outcome} onChange={(e) => setEdit({ ...edit, outcome: e.target.value })} className="h-8 text-[12.5px] text-foreground" />
            </label>
          </div>
          <div className="flex gap-2">
            <Button size="sm" type="submit" disabled={!online}>
              <Check aria-hidden /> Save
            </Button>
            <Button size="sm" type="button" variant="ghost" onClick={() => setEdit(null)}>
              Cancel
            </Button>
            <span className="self-center text-xs text-muted-foreground">The agents never overwrite what you edit.</span>
          </div>
        </form>
      ) : (
        <>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <h2 className="text-[16px] leading-snug font-semibold">
                <VariableText text={w.title} field="title" />
                {edited.title && <span className="ml-2 align-middle text-xs font-normal text-muted-foreground">edited by you</span>}
              </h2>
              {w.textRemoved?.renamed.includes("title") && w.title === "Untitled workflow" && (
                <p className="text-xs text-muted-foreground">
                  memoryd removed its earlier title, which repeated a detail found only in{" "}
                  {w.textRemoved.reason === "excluded" ? "an app or site you excluded" : "a time you forgot"}. Use the pencil to name it.
                </p>
              )}
              <p className="mt-1 text-[12.5px] text-muted-foreground">
                <VariableText text={w.description} field="description" />
                {staleTag("description")}
              </p>
            </div>
            <Button
              size="icon-xs"
              variant="ghost"
              title="Edit"
              aria-label="Edit the title, description, start and end"
              onClick={() => setEdit({ title: w.title, description: w.description, trigger: w.trigger, outcome: w.outcome })}
            >
              <Pencil aria-hidden />
            </Button>
          </div>
          <div className="mt-3 grid grid-cols-1 gap-2 text-[12.5px] @xl/main:grid-cols-[1fr_auto_1fr] @xl/main:items-center">
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Starts when</div>
              <VariableText text={w.trigger} field="trigger" />
              {staleTag("trigger")}
            </div>
            <ArrowRight className="mx-auto hidden size-4 text-muted-foreground @xl/main:block" aria-hidden />
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Ends with</div>
              <VariableText text={w.outcome} field="outcome" />
              {staleTag("outcome")}
            </div>
          </div>
        </>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground">
        <span className="flex items-center gap-1">
          <Repeat className="size-3.5" aria-hidden /> {w.frequency}
        </span>
        {w.timing && (
          <span className="flex items-center gap-1">
            <Clock className="size-3.5" aria-hidden /> {minutes(w.timing.averageMinutes)} per run
          </span>
        )}
        {w.apps.map((a) => (
          <Pill key={a}>{a}</Pill>
        ))}
      </div>
      <Standing w={w} sharing={sharing} />
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t pt-3">
        <ToggleGroup
          data-tour="workflow-review"
          type="single"
          size="sm"
          variant="outline"
          value={w.reviewStatus}
          disabled={!online}
          onValueChange={(v) => v && v !== w.reviewStatus && void save({ expected_revision: w.revision, review_status: v as ReviewStatus })}
          aria-label="Your review"
        >
          {(Object.keys(REVIEW) as ReviewStatus[]).map((s) => (
            <ToggleGroupItem key={s} value={s} className="h-7 px-2.5 text-xs">
              {REVIEW[s].label}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <span className="flex-1" />
        {w.reviewStatus === "reviewed" && !w.archived && (
          // Automate my work: the finder, started for this workflow from the Automations screen
          <Button size="xs" variant="outline" asChild>
            <a href={href("/automations", { workflow: w.id })}>
              <Wand2 aria-hidden /> Automate this
            </a>
          </Button>
        )}
        <ShareWithTeamButton w={w} />
        <Button size="xs" variant="outline" onClick={exportMd} disabled={!online}>
          <Download aria-hidden /> Markdown
        </Button>
        <Button size="xs" variant="outline" disabled={!online} onClick={() => save({ expected_revision: w.revision, archived: !w.archived })}>
          {w.archived ? <ArchiveRestore aria-hidden /> : <Archive aria-hidden />} {w.archived ? "Restore" : "Archive"}
        </Button>
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        Mapped by the workflow agents · last checked {fmtWhen(w.lastReviewedAt)} · revision {w.revision}
        {w.lastChangedBy === "owner" && " · last changed by you"}
      </p>
    </section>
  )
}

/** Whether agents can get it and why, what happened to its evidence, and how well the evidence supports it. */
function Standing({ w, sharing }: { w: CatalogWorkflow; sharing?: Sharing | null }) {
  const sh = sharingText(sharing, w.reviewReset)
  const rr = w.reviewReset
  const lines = markerLines(w)
  const stale = staleProse(w)
  const q = w.quality
  return (
    <div className="mt-3 space-y-2.5 border-t pt-3 text-[12.5px]">
      {sh && (
        <div data-tour="workflow-sharing" className="flex flex-wrap items-center gap-2">
          <Pill tone={sh.shared ? "ok" : "muted"} dot>
            {sh.label}
          </Pill>
          <span className="text-xs text-muted-foreground">{sh.why}</span>
        </div>
      )}
      {rr?.reason === "changed" && (
        <p className="flex items-start gap-1.5 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
          <span>
            The workflow agents changed it after your review
            {rr.reviewedRevision != null ? ` (you reviewed revision ${rr.reviewedRevision}; this is revision ${rr.revision})` : ""}. What
            to do: read it again (earlier versions are under Earlier versions below), then mark it reviewed or needs edits.
          </span>
        </p>
      )}
      {stale && (
        <p className="text-xs text-muted-foreground">
          <StaleTag why={stale} className="ml-0 mr-1.5" />
          marks text the workflow agents wrote earlier. {stale}
        </p>
      )}
      {lines.length > 0 && (
        <div className="rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
          <ul className="space-y-0.5">
            {lines.map((l) => (
              <li key={l} className="flex items-start gap-1.5">
                <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
                {l}
              </li>
            ))}
          </ul>
          {rr?.reason === "evidence_deleted" && (
            <p className="mt-1 pl-5">What to do: check that the steps marked below still describe what you do, then mark it reviewed.</p>
          )}
        </div>
      )}
      <div className="flex flex-wrap items-start gap-2">
        <Pill tone={GRADE[q.grade].tone} dot>
          {GRADE[q.grade].label}
        </Pill>
        <div className="min-w-0 flex-1 text-xs text-muted-foreground">
          <p>{q.reasons.map((r) => r.replace(/\.$/, "")).join(" · ")}.</p>
          <p>
            The grade says how much of your memory supports this map, counted from what the record still shows; it drops when
            evidence is deleted or expires. It does not say the steps are right: that is your review.
          </p>
        </div>
      </div>
    </div>
  )
}
