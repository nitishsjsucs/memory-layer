import { useState } from "react"
import { Archive, ArchiveRestore, ArrowRight, Check, Clock, Download, Pencil, Repeat } from "lucide-react"
import { api, type CatalogWorkflow, type ReviewStatus, type WorkflowEdit } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhen } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { Pill } from "@/components/bits"
import { GRADE, minutes, REVIEW } from "./labels"

type Fields = Pick<CatalogWorkflow, "title" | "description" | "trigger" | "outcome">

export function Header({ w, onChanged }: { w: CatalogWorkflow; onChanged: () => void }) {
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
          <div className="grid gap-2 sm:grid-cols-2">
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
                {w.title}
                {edited.title && <span className="ml-2 align-middle text-xs font-normal text-muted-foreground">edited by you</span>}
              </h2>
              <p className="mt-1 text-[12.5px] text-muted-foreground">{w.description}</p>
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
          <div className="mt-3 grid gap-2 text-[12.5px] sm:grid-cols-[1fr_auto_1fr] sm:items-center">
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Starts when</div>
              {w.trigger}
            </div>
            <ArrowRight className="mx-auto hidden size-4 text-muted-foreground sm:block" aria-hidden />
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Ends with</div>
              {w.outcome}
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
        <Pill tone={GRADE[w.quality.grade].tone} dot title={w.quality.reasons.join("\n")}>
          {GRADE[w.quality.grade].label}
        </Pill>
        {w.apps.map((a) => (
          <Pill key={a}>{a}</Pill>
        ))}
      </div>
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
