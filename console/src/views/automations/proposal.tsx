// One proposal from the automation finder: everything it proposes, the prompt in full, the owner's edits, exactly what
// approving would write and what it could read, then Approve or Dismiss. Nothing exists until Approve.
import { useState } from "react"
import { Check, ChevronDown, ChevronRight, CircleAlert, FileText, Hand, ShieldCheck, Wrench, X } from "lucide-react"
import { api, type AutomationProposal, type AutomationsStatus, type ProposalEdits } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhen } from "@/lib/format"
import { href, useAsync, useDebounced } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingBlock } from "@/components/states"
import { PathText } from "@/components/path"
import { ModelPicker, SchedulePicker, ScopeList, scheduleLabel, ToolsPicker } from "./shared"

const CONFIDENCE_TONE = { high: "ok", medium: "muted", low: "warn" } as const

export function ProposalCard({ p, status }: { p: AutomationProposal; status: AutomationsStatus }) {
  const { online } = useConnection()
  const [prompt, setPrompt] = useState(p.prompt)
  const [tools, setTools] = useState(p.tools)
  const [schedule, setSchedule] = useState("manual")
  const [model, setModel] = useState(p.preview?.model ?? status.default_model)
  const [showFile, setShowFile] = useState(false)
  const [busy, setBusy] = useState(false)
  const [dismissing, setDismissing] = useState(false)
  const repair = p.action === "repair"
  const edits: ProposalEdits = {
    ...(prompt !== p.prompt ? { prompt } : {}),
    ...(tools.join() !== p.tools.join() ? { tools } : {}),
    ...(repair ? {} : { schedule }), // a repair keeps the automation's schedule and switch
    model,
  }
  const edited = prompt !== p.prompt || tools.join() !== p.tools.join()
  const wanted = useDebounced(JSON.stringify(edits), 400) // a string, so an unchanged edit does not redraw
  const preview = useAsync(() => api.previewProposal(p.id, JSON.parse(wanted) as ProposalEdits), [p.id, wanted], {
    enabled: online && !p.problem,
  })
  const plan = preview.data ?? p.preview
  const id = `prop-${p.id}`
  const wf = p.workflow

  const approve = async () => {
    setBusy(true)
    const r = await runAction(() => api.approveProposal(p.id, edits), "Approved. It is switched off until you switch it on.")
    setBusy(false)
    if (r) invalidate("routine", "consent")
  }
  const dismiss = async () => {
    await runAction(() => api.dismissProposal(p.id))
    invalidate("routine")
  }

  return (
    <article aria-labelledby={`${id}-title`} className="rounded-xl border border-sky-500/40 bg-card p-4 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={`${id}-title`} className="text-[15px] font-semibold">
          {p.title}
        </h3>
        {p.action === "repair" ? (
          <Pill tone="warn">
            <Wrench className="size-3" aria-hidden /> Repair of {p.repairs}
          </Pill>
        ) : (
          <Pill tone="outline">New automation</Pill>
        )}
        <Pill tone={CONFIDENCE_TONE[p.confidence] ?? "muted"}>{p.confidence} confidence</Pill>
        <span className="flex-1" />
        <span className="text-xs text-muted-foreground">Proposed {fmtWhen(p.created_at)}</span>
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        Written by Memory Layer's automation finder from your memory. Read it as a suggestion: nothing exists until you approve it.
      </p>

      <dl className="mt-3 grid grid-cols-1 gap-x-4 gap-y-2 text-[12.5px] @xl/main:grid-cols-[130px_1fr]">
        <dt className="text-muted-foreground">For the workflow</dt>
        <dd>
          {wf ? (
            <>
              <a className="item-link font-medium" href={href("/workflows", { wf: wf.id })}>
                {wf.title ?? wf.id}
              </a>
              {wf.steps.length > 0 && (
                <span className="text-muted-foreground">
                  {" "}
                  · steps {wf.steps.map((s) => `${s.n}${s.name ? ` (${s.name})` : ""}`).join(", ")} of {wf.step_count}
                </span>
              )}
            </>
          ) : (
            <span className="text-muted-foreground">That workflow is no longer in the catalog.</span>
          )}
        </dd>
        <dt className="text-muted-foreground">How often</dt>
        <dd>
          {p.evidence ? (
            <>
              memoryd counted {p.evidence.days} day{p.evidence.days === 1 ? "" : "s"} and {p.evidence.occasions} separate occasion
              {p.evidence.occasions === 1 ? "" : "s"} in its verified evidence
              {p.evidence.average_minutes ? `, about ${Math.round(p.evidence.average_minutes)} min each` : ""}.
            </>
          ) : (
            "—"
          )}
        </dd>
        <dt className="text-muted-foreground">Each time it runs</dt>
        <dd>{p.does}</dd>
        <dt className="text-muted-foreground">It hands back</dt>
        <dd>{p.result}</dd>
        <dt className="text-muted-foreground">What you gain</dt>
        <dd>{p.benefit}</dd>
        <dt className="text-muted-foreground">Stays with you</dt>
        <dd>
          <ul className="space-y-0.5">
            {p.owner_keeps.map((k) => (
              <li key={k} className="flex gap-1.5">
                <Hand className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden /> {k}
              </li>
            ))}
          </ul>
        </dd>
        <dt className="text-muted-foreground">Suggested schedule</dt>
        <dd>
          {scheduleLabel(p.schedule)}
          {p.schedule_reason && <span className="text-muted-foreground"> · {p.schedule_reason}</span>}
        </dd>
        <dt className="text-muted-foreground">A test run should show</dt>
        <dd>{p.success_test}</dd>
        {p.coverage && (
          <>
            <dt className="text-muted-foreground">Already covered?</dt>
            <dd>{p.coverage}</dd>
          </>
        )}
      </dl>

      {p.text_removed && (
        <p className="mt-2 text-xs text-warn-fg">
          memoryd removed text from this proposal that repeated a detail no longer in your memory ({p.text_removed.reason}).
        </p>
      )}

      <div className="mt-4 grid grid-cols-1 gap-4 border-t pt-3 @3xl/main:grid-cols-[1fr_260px]">
        <div className="min-w-0 space-y-1">
          <label htmlFor={`${id}-prompt`} className="text-xs font-medium text-muted-foreground">
            The prompt it will run with (in full; you can edit it)
          </label>
          <Textarea
            id={`${id}-prompt`}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            rows={12}
            className="font-mono text-xs"
            aria-describedby={`${id}-prompt-help`}
          />
          <p id={`${id}-prompt-help`} className="text-xs text-muted-foreground">
            memoryd puts its own fixed rules above this (read-only, its own purpose, one result). {edited && "Edited by you."}
            {prompt !== p.prompt && (
              <button type="button" className="ml-1 underline underline-offset-2" onClick={() => setPrompt(p.prompt)}>
                Undo my edits
              </button>
            )}
          </p>
        </div>
        <div className="space-y-3">
          <ToolsPicker within={p.tools} value={tools} onChange={setTools} allowed={status.allowed_tools} disabled={!online} idPrefix={id} />
          {!repair && (
            <div>
              <div className="text-xs font-medium text-muted-foreground">Schedule after you switch it on</div>
              <SchedulePicker value={schedule} onChange={setSchedule} disabled={!online} label="Schedule" className="mt-1" />
            </div>
          )}
          <div>
            <div id={`${id}-model`} className="text-xs font-medium text-muted-foreground">
              Model
            </div>
            <ModelPicker value={model} onChange={setModel} models={status.models} disabled={!online} labelledBy={`${id}-model`} />
          </div>
        </div>
      </div>

      <section aria-label="What approving creates" className="mt-4 rounded-lg border bg-background/60 p-3">
        <p className="flex items-start gap-2 text-[13px] font-medium">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok-fg" aria-hidden />
          {status.can_do}
        </p>
        {preview.error ? (
          <p role="alert" className="mt-2 flex items-start gap-1.5 text-xs text-bad-fg">
            <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {preview.error.message}
          </p>
        ) : plan ? (
          <>
            <div className="mt-2 text-xs font-medium text-muted-foreground">It could read, until you delete it:</div>
            <ScopeList lines={plan.scope} className="mt-1" />
            <p className="mt-2 text-xs text-muted-foreground">
              Approving writes one file, <PathText path={plan.path} />, as {plan.automation_id}, switched off. It gets its
              own agent id, and its access shows under{" "}
              <a href={href("/agents")} className="item-link underline">
                Agents
              </a>{" "}
              and on every receipt it leaves.
            </p>
            <Button size="xs" variant="ghost" className="mt-1 -ml-1.5" aria-expanded={showFile} onClick={() => setShowFile((v) => !v)}>
              {showFile ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />}
              <FileText aria-hidden /> {showFile ? "Hide" : "Show"} the exact file
            </Button>
            {showFile && (
              <pre className="mt-1 max-h-[360px] overflow-auto rounded-md border bg-muted/40 p-2 font-mono text-xs whitespace-pre-wrap">
                {plan.file}
              </pre>
            )}
          </>
        ) : preview.loading ? (
          <LoadingBlock label="Checking the proposal…" className="py-3" />
        ) : null}
      </section>

      {p.problem && <ErrorBlock title="It can't be approved as it stands" error={p.problem} className="py-4" />}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" onClick={approve} disabled={!online || busy || !!p.problem || !!preview.error}>
          <Check aria-hidden /> {repair ? "Approve the repair" : "Approve, switched off"}
        </Button>
        <Button size="sm" variant="outline" onClick={() => setDismissing(true)} disabled={!online || busy}>
          <X aria-hidden /> Dismiss
        </Button>
        <span className="text-xs text-muted-foreground">
          {repair ? "The repair replaces its prompt and tools; its schedule and switch stay as they are." : "A test run comes next: nothing runs on a schedule until you switch it on."}
        </span>
      </div>
      <ConfirmDialog
        open={dismissing}
        onOpenChange={setDismissing}
        title="Dismiss this proposal?"
        confirmLabel="Dismiss"
        onConfirm={() => {
          setDismissing(false)
          void dismiss()
        }}
      >
        <p>It is deleted. Nothing was created from it. The finder may propose something like it again on a later run.</p>
      </ConfirmDialog>
    </article>
  )
}
