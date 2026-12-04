// The Automations screen (Automate my work): the automation finder, the proposals it made, and the automations the owner
// approved. Follows memoryd's `routine` events (no polling): a run starting or ending, a proposal, an approval, an edit.
import { CircleAlert, Film, Loader2, Sparkles, Wand2, X } from "lucide-react"
import { api, sampleRunLabel, type AutomationsStatus } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtWhen } from "@/lib/format"
import { href, navigate, useAsync, useRoute } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { EmptyState, PageHeader, Pill, SectionLabel } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { AutomationCard } from "./automation"
import { ProposalCard } from "./proposal"
import { ScopeList, useFinderAck } from "./shared"

export function AutomationsView() {
  const { online } = useConnection()
  const route = useRoute()
  const workflow = route.query.get("workflow")
  const state = useAsync(() => api.automations(), [], { enabled: online, refreshOn: ["routine", "consent", "catalog", "forget"] })
  const s = state.data

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1180px] space-y-4">
        <PageHeader
          title="Automations"
          description="Small read-only agents that prepare the work you repeat, from the workflows you reviewed. Memory Layer's automation finder proposes one at a time; nothing exists until you approve it, and each reads only inside the scope you approved."
          actions={s && <FindButtons status={s} />}
        />
        {workflow && s && <AutomateThis workflowId={workflow} status={s} />}
        {!s ? (
          <div className="rounded-xl border bg-card">
            {state.error ? (
              <ErrorBlock title="Automations are not available" error={state.error} onRetry={state.reload} />
            ) : online ? (
              <LoadingRows rows={3} label="Loading automations" />
            ) : (
              <EmptyState icon={Wand2} title="Waiting for memoryd" />
            )}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 @3xl/main:grid-cols-[1fr_300px]">
            <div className="min-w-0 space-y-5">
              <FinderStrip status={s} />
              {s.proposals.length > 0 && (
                <section data-tour="auto-proposals" className="space-y-2" aria-labelledby="auto-proposals">
                  <SectionLabel right={<span className="text-warn-fg">{s.proposals.length} waiting for you</span>}>
                    <span id="auto-proposals">Proposed</span>
                  </SectionLabel>
                  {s.proposals.map((p) => (
                    <ProposalCard key={p.id} p={p} status={s} />
                  ))}
                </section>
              )}
              <section data-tour="auto-list" className="space-y-2" aria-labelledby="auto-list">
                <SectionLabel right={<StaleNote state={state} />}>
                  <span id="auto-list">Your automations</span>
                </SectionLabel>
                {s.automations.length === 0 ? (
                  <div className="rounded-xl border border-dashed bg-card">
                    <EmptyState icon={Wand2} title="No automations yet" action={<FindButtons status={s} compact />}>
                      Mark the workflows you repeat as reviewed on{" "}
                      <a href={href("/workflows")} className="item-link underline">
                        Workflows
                      </a>
                      , then let the finder look for one worth automating. It proposes
                      at most one per run, and only for work your memory shows on at least 2 days or 3 separate occasions.
                    </EmptyState>
                  </div>
                ) : (
                  s.automations.map((a) => <AutomationCard key={a.id} a={a} status={s} />)
                )}
              </section>
            </div>
            <aside className="space-y-4">
              <HowItWorks status={s} />
            </aside>
          </div>
        )}
      </div>
    </div>
  )
}

/** "Find something to automate" (asks first on this Mac), and in the sandbox a replay of the finder's sample run. */
function FindButtons({ status, compact }: { status: AutomationsStatus; compact?: boolean }) {
  const { online } = useConnection()
  const demo = useAppState((x) => !!x.status?.demo)
  const { guard, dialog } = useFinderAck(status.finder_scope)
  const looking = status.finder?.state === "running"
  const start = () => guard(() => void runAction(() => api.findAutomation({}), "The automation finder started").then(() => invalidate("routine")))
  const replay = () => void runAction(() => api.demoProposeAutomation(0.3)).then(() => invalidate("routine"))
  const sample = status.samples?.finder
  const label = sampleRunLabel(sample) // from the fixture itself: "sample run" unless it was recorded from a model
  return (
    <>
      {demo && !compact && (
        <Button
          size="sm"
          variant="outline"
          disabled={!online || looking}
          onClick={replay}
          title={`Replays a ${label} of the finder${sample?.made === "recorded" ? "" : ", written by hand"}: same tool, same checks, a real proposal, no model`}
        >
          <Film aria-hidden /> {sample?.made === "recorded" ? "Replay recorded proposal" : "Replay sample proposal"}
        </Button>
      )}
      <Button size="sm" disabled={!online || looking || !status.finder} onClick={start}>
        {looking ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
        {looking ? "Looking…" : "Find something to automate"}
      </Button>
      {dialog}
    </>
  )
}

/** What the finder is doing, or how its last run ended (its closing sentence is the model's: shown as text). */
function FinderStrip({ status }: { status: AutomationsStatus }) {
  const f = status.finder
  if (!f) {
    return (
      <p role="alert" className="flex items-center gap-1.5 text-xs text-bad-fg">
        <CircleAlert className="size-3.5" aria-hidden /> The automation finder is not loaded, so it can't propose anything.
      </p>
    )
  }
  const run = f.last_run
  if (f.state !== "running" && !run) return null
  const looking = f.state === "running"
  return (
    <div
      role="status"
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-[12.5px]",
        looking ? "border-sky-500/40 bg-sky-500/5" : "bg-card",
      )}
    >
      {looking ? <Loader2 className="size-4 animate-spin text-sky-600" aria-hidden /> : <Sparkles className="size-4 text-muted-foreground" aria-hidden />}
      <span className="font-medium">{looking ? "The automation finder is reading your reviewed workflows and last week" : "The finder's last run"}</span>
      {!looking && run && (
        <>
          <Pill tone={run.state === "finished" ? "ok" : run.state === "failed" || run.state === "timed_out" ? "bad" : "muted"} dot>
            {run.state.replace("_", " ")}
          </Pill>
          <span className="text-muted-foreground">{fmtWhen(run.finished_at ?? run.started_at)}</span>
          {(run.note || run.error) && <span className="w-full text-muted-foreground">{run.note ?? run.error}</span>}
        </>
      )}
    </div>
  )
}

/** Opened from a reviewed workflow's "Automate this": memoryd's count, and the finder started for that workflow. */
function AutomateThis({ workflowId, status }: { workflowId: string; status: AutomationsStatus }) {
  const { online } = useConnection()
  const check = useAsync(() => api.workflowAutomationCheck(workflowId), [workflowId], { enabled: online, refreshOn: ["catalog", "routine"] })
  const { guard, dialog } = useFinderAck(status.finder_scope)
  const c = check.data
  const looking = status.finder?.state === "running"
  const close = () => navigate("/automations")
  const start = () =>
    guard(() =>
      void runAction(() => api.findAutomation({ workflow_id: workflowId }), "The automation finder started on this workflow").then(() => {
        invalidate("routine")
        close()
      }),
    )
  return (
    <section aria-label="Automate this workflow" className="rounded-xl border border-sky-500/40 bg-card p-3 text-[12.5px]">
      <div className="flex items-start gap-2">
        <Wand2 className="mt-0.5 size-4 shrink-0 text-sky-600" aria-hidden />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="font-medium">Automate this workflow</div>
          {check.error ? (
            <p className="text-bad-fg">{check.error.message}</p>
          ) : !c ? (
            <p className="text-muted-foreground">Checking it…</p>
          ) : (
            <>
              <p className="text-muted-foreground">
                memoryd counted {c.days} day{c.days === 1 ? "" : "s"} and {c.occasions} separate occasion{c.occasions === 1 ? "" : "s"} in its
                verified evidence.{" "}
                {c.can_start ? "The finder looks at this workflow first and proposes at most one automation for you to approve." : c.reason}
              </p>
              {c.automations.length > 0 && (
                <p className="text-muted-foreground">Already automated by {c.automations.join(", ")}: the finder proposes a repair or nothing new.</p>
              )}
            </>
          )}
        </div>
        <Button size="xs" disabled={!online || !c?.can_start || looking} onClick={start}>
          <Sparkles aria-hidden /> {looking ? "The finder is busy" : "Find an automation for it"}
        </Button>
        <Button size="icon-xs" variant="ghost" aria-label="Close" onClick={close}>
          <X aria-hidden />
        </Button>
      </div>
      {dialog}
    </section>
  )
}

function HowItWorks({ status }: { status: AutomationsStatus }) {
  return (
    <section aria-labelledby="auto-how" className="rounded-xl border bg-card p-4 text-[12.5px] shadow-xs">
      <SectionLabel>
        <span id="auto-how">How it works</span>
      </SectionLabel>
      <ol className="mt-2 list-decimal space-y-1.5 pl-4 text-muted-foreground">
        <li>The finder reads the workflows you reviewed and your last week, and proposes at most one automation, or a repair of one.</li>
        <li>memoryd checks it: the workflow is reviewed and repeats, its steps exist, its tools only read. You read it in full here.</li>
        <li>You approve it, maybe with edits. It is created switched off, with its own agent id and its own narrow access.</li>
        <li>Test it, then switch it on and give it a schedule. Each run leaves receipts and keeps its result here.</li>
      </ol>
      <p className="mt-3 font-medium">What an automation can do</p>
      <p className="mt-1 text-muted-foreground">{status.can_do}</p>
      {status.finder_scope && (
        <>
          <p className="mt-3 font-medium">What the finder can read</p>
          <ScopeList lines={status.finder_scope} className="mt-1" />
        </>
      )}
      <p className="mt-3 text-xs text-muted-foreground">
        Forget reaches here too: a result built from a moment you forget, exclude or let expire is deleted.
      </p>
    </section>
  )
}
