// Compare: one of your workflows next to a teammate's version of the same job, computed on this Mac, and the team
// learning agent's suggestions beside the step each one quotes. Nothing changes until you adopt a suggestion.
import { useEffect, useMemo, useState } from "react"
import { Check, CircleAlert, FlaskConical, GitCompareArrows, Loader2, ReceiptText, Sparkles, X } from "lucide-react"
import {
  api,
  type CompareRow,
  sampleRunLabel,
  type Sample,
  type Suggestion,
  type SuggestRun,
  type SuggestRunState,
  type TeamCompare,
  type TeamOverview,
  type TimingDiff,
} from "@/lib/api"
import { hasSeen, setSeen } from "@/lib/ack"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtWhen, fmtWhenDay } from "@/lib/format"
import { currentQuery, href, navigate, replaceRoute, useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { EmptyState, Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingBlock, StaleNote } from "@/components/states"
import { Panel, plural } from "./bits"

const SEEN_KEY = "team-learn-send"

const RUN_LABEL: Record<SuggestRunState, string> = {
  starting: "Starting",
  running: "Running",
  finished: "Finished",
  failed: "Failed",
  timed_out: "Timed out",
  stopped: "Stopped",
}

const STATUS_LABEL: Record<CompareRow["status"], string> = {
  both: "In both",
  left_only: "Only in yours",
  right_only: "Only in theirs",
}

const minutes = (n: number) => `${Number.isInteger(n) ? n : n.toFixed(1)} min`

export function ComparePanel({ o, workflowId, itemId }: { o: TeamOverview; workflowId: string | null; itemId: string | null }) {
  const { online } = useConnection()
  const lib = useAsync(() => api.teamLibrary({ kind: "workflow" }), [], { enabled: online, refreshOn: ["team", "catalog"] })
  const mine = lib.data?.workflows ?? []
  const theirs = useMemo(() => (lib.data?.items ?? []).filter((i) => !i.own && i.kind === "workflow"), [lib.data])
  const pick = (q: { workflow?: string; item?: string }) => navigate("/team", { ...currentQuery(), tab: "compare", ...q })
  const item = itemId ? theirs.find((i) => i.id === itemId) : undefined
  // Arriving with only a teammate's item ("Compare with yours"): preselect your workflow memoryd matched it to.
  const best = item?.match?.workflow_id
  useEffect(() => {
    if (!workflowId && best && mine.some((w) => w.id === best)) replaceRoute("/team", { ...currentQuery(), tab: "compare", workflow: best })
  }, [workflowId, best, mine])
  const unreviewed = !workflowId && item && !item.match ? item.unreviewed_match : null

  return (
    <Panel
      id="team-compare"
      title="Compare"
      description="One of your workflows next to a teammate's version of the same job, step by step. Computed on this Mac; nothing is sent to compare."
      actions={<StaleNote state={lib} />}
    >
      {!lib.data ? (
        lib.error ? (
          <ErrorBlock title="Couldn't read the workflows to compare" error={lib.error} onRetry={lib.reload} />
        ) : (
          <LoadingBlock label="Loading workflows…" />
        )
      ) : mine.length === 0 ? (
        <EmptyState
          icon={GitCompareArrows}
          title="No reviewed workflow of yours yet"
          action={
            <Button size="sm" variant="outline" asChild>
              <a href={href("/workflows", unreviewed ? { wf: unreviewed.workflow_id, review: "1" } : {})}>
                {unreviewed ? `Review “${unreviewed.title}”` : "Open your workflows"}
              </a>
            </Button>
          }
        >
          Only a workflow you marked reviewed can be compared with a teammate's.
          {unreviewed && ` Your “${unreviewed.title}” looks like the same job, but you have not reviewed it yet.`}
        </EmptyState>
      ) : theirs.length === 0 ? (
        <EmptyState icon={GitCompareArrows} title="No teammate workflows to compare with">
          When a teammate you pinned shares a workflow, scan and it appears here.
        </EmptyState>
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <label className="space-y-1 text-xs text-muted-foreground">
              <span className="block">Your workflow</span>
              <Select value={workflowId ?? ""} onValueChange={(v) => pick({ workflow: v })}>
                <SelectTrigger size="sm" className="w-72 text-[12.5px] text-foreground" aria-label="Your workflow">
                  <SelectValue placeholder="Pick one of yours" />
                </SelectTrigger>
                <SelectContent>
                  {mine.map((w) => (
                    <SelectItem key={w.id} value={w.id} className="text-[12.5px]">
                      {w.title}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </label>
            <label className="space-y-1 text-xs text-muted-foreground">
              <span className="block">A teammate's workflow</span>
              <Select
                value={itemId ?? ""}
                onValueChange={(v) => {
                  const match = theirs.find((i) => i.id === v)?.match?.workflow_id
                  pick({ item: v, ...(!workflowId && match ? { workflow: match } : {}) })
                }}
              >
                <SelectTrigger size="sm" className="w-80 text-[12.5px] text-foreground" aria-label="A teammate's workflow">
                  <SelectValue placeholder="Pick a teammate's" />
                </SelectTrigger>
                <SelectContent>
                  {theirs.map((i) => (
                    <SelectItem key={i.id} value={i.id} className="text-[12.5px]">
                      {i.title} · {i.author_name ?? i.author.slice(0, 8)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </label>
          </div>
          {unreviewed && (
            <p role="status" className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
              <CircleAlert className="size-3.5 shrink-0" aria-hidden />
              <span>
                None of yours is offered for this one: your “{unreviewed.title}” looks like the same job, but you have not reviewed it yet,
                and only reviewed workflows are compared.
              </span>
              <a href={href("/workflows", { wf: unreviewed.workflow_id, review: "1" })} className="item-link font-medium underline">
                Review it
              </a>
            </p>
          )}
          {item && !item.match && !item.unreviewed_match && !workflowId && (
            <p className="text-xs text-muted-foreground">
              None of your reviewed workflows looks like the same job as “{item.title}”. Pick one of yours to compare anyway.
            </p>
          )}
          {workflowId && itemId ? (
            <Comparison key={`${workflowId}|${itemId}`} o={o} workflowId={workflowId} itemId={itemId} />
          ) : (
            <p className="text-xs text-muted-foreground">Pick one of your workflows and a teammate's to see them side by side.</p>
          )}
        </div>
      )}
    </Panel>
  )
}

function Comparison({ o, workflowId, itemId }: { o: TeamOverview; workflowId: string; itemId: string }) {
  const { online } = useConnection()
  const cmp = useAsync(() => api.teamCompare(workflowId, itemId), [workflowId, itemId], { enabled: online, refreshOn: ["team", "catalog"] })
  const sug = useAsync(() => api.teamSuggestions(workflowId, itemId), [workflowId, itemId], {
    enabled: online,
    refreshOn: ["team", "routine"],
  })
  if (!cmp.data) {
    return cmp.error ? (
      <ErrorBlock title="Couldn't compare these two" error={cmp.error} onRetry={cmp.reload} />
    ) : (
      <LoadingBlock label="Comparing on this Mac…" />
    )
  }
  const c = cmp.data
  const suggestions = sug.data?.suggestions ?? []
  const placed = new Set<string>()
  const byRow = c.rows.map((r) => {
    const here = r.right == null ? [] : suggestions.filter((s) => s.their_step === r.right)
    here.forEach((s) => placed.add(s.id))
    return here
  })
  const unplaced = suggestions.filter((s) => !placed.has(s.id))
  const author = c.item.author_name ?? "your teammate"
  return (
    <div className="space-y-4">
      <div className="space-y-1">
        <p className="text-[12.5px]">{c.summary}</p>
        <p className="text-xs text-muted-foreground">
          Computed on this Mac. {c.method && `Method: ${c.method}. `}
          {author} shared version {c.item.version} on {fmtWhenDay(c.item.created)}.
        </p>
        {c.timing && <TimingLine t={c.timing} labels={c.labels} />}
      </div>
      <SuggestControls
        o={o}
        c={c}
        run={sug.data?.run ?? null}
        running={!!sug.data?.running}
        sample={sug.data?.sample ?? o.suggest.sample ?? null}
        onStarted={sug.reload}
      />
      <div role="table" aria-label={`${c.labels.left} and ${c.labels.right}, step by step`} className="overflow-x-auto rounded-lg border">
        <div role="rowgroup">
          <div role="row" className="grid min-w-[760px] grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.15fr)] gap-3 border-b bg-muted/40 px-3 py-1.5 text-xs font-medium text-muted-foreground">
            <span role="columnheader">{c.labels.left}</span>
            <span role="columnheader">{c.labels.right}</span>
            <span role="columnheader">Suggestions</span>
          </div>
        </div>
        <div role="rowgroup" className="divide-y">
          {c.rows.map((r, idx) => (
            <div
              role="row"
              key={`${r.left ?? "-"}:${r.right ?? "-"}:${idx}`}
              className="grid min-w-[760px] grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.15fr)] gap-3 px-3 py-2 text-[12.5px]"
            >
              <StepCell n={r.left} name={r.left_name} minutesOf={r.timing?.left_minutes} empty="Not in yours" />
              <StepCell n={r.right} name={r.right_name} minutesOf={r.timing?.right_minutes} empty="Not in theirs" status={r.status} />
              <div role="cell" className="space-y-2">
                {byRow[idx].map((s) => (
                  <SuggestionCard key={s.id} s={s} workflowTitle={c.workflow.title} onChanged={sug.reload} />
                ))}
              </div>
            </div>
          ))}
        </div>
      </div>
      {unplaced.length > 0 && (
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">Other suggestions</p>
          {unplaced.map((s) => (
            <SuggestionCard key={s.id} s={s} workflowTitle={c.workflow.title} onChanged={sug.reload} />
          ))}
        </div>
      )}
      {sug.error && !sug.data && <ErrorBlock title="Couldn't read the suggestions" error={sug.error} onRetry={sug.reload} className="py-4" />}
    </div>
  )
}

function StepCell({
  n,
  name,
  minutesOf,
  empty,
  status,
}: {
  n: number | null
  name: string | null
  minutesOf?: number
  empty: string
  status?: CompareRow["status"]
}) {
  return (
    <div role="cell" className="min-w-0 space-y-0.5">
      {n == null ? (
        <p className="text-xs text-muted-foreground italic">{empty}</p>
      ) : (
        <p>
          <span className="mr-1.5 font-mono text-xs text-muted-foreground">{n}.</span>
          {name}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-1.5">
        {status && status !== "both" && <Pill tone="outline">{STATUS_LABEL[status]}</Pill>}
        {minutesOf != null && <span className="text-xs text-muted-foreground">{minutes(minutesOf)}</span>}
      </div>
    </div>
  )
}

/** Both totals, as numbers. Shown only when both sides carry timing; never a ranking. */
function TimingLine({ t, labels }: { t: TimingDiff; labels: { left: string; right: string } }) {
  return (
    <p className="text-xs text-muted-foreground">
      Typical time: {labels.left} {minutes(t.left_minutes)}, {labels.right} {minutes(t.right_minutes)}. Their timing is shown because
      they chose to share it.
    </p>
  )
}

function SuggestControls({
  o,
  c,
  run,
  running,
  sample,
  onStarted,
}: {
  o: TeamOverview
  c: TeamCompare
  run: SuggestRun | null
  running: boolean
  /** How the sandbox's replayable suggestion run was made (its fixture says), so it is never called recorded by mistake. */
  sample: Sample | null
  onStarted: () => void
}) {
  const label = sampleRunLabel(sample)
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const author = c.item.author_name ?? "your teammate"
  const active = running || o.suggest.running || run?.state === "running" || run?.state === "starting"
  const blocked = !!o.suggest.busy && !active
  const go = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true)
    await runAction(fn, done)
    setBusy(false)
    onStarted()
    invalidate("routine", "team")
  }
  const start = () => go(() => api.startSuggestions(c.workflow.id, c.item.id), "The team learning agent started")
  return (
    <div className="space-y-2 rounded-lg border bg-background/60 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          disabled={!online || busy || active || blocked}
          onClick={() => (hasSeen(SEEN_KEY) ? void start() : setAsking(true))}
        >
          {active ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />} Suggest what I could adopt
        </Button>
        {demo && (
          <Button
            size="sm"
            variant="outline"
            disabled={!online || busy || active}
            title={`Replays the team learning agent's ${label}${sample?.made === "recorded" ? "" : ", written by hand"}: same tools and checks, no model`}
            onClick={() => go(() => api.demoTeamSuggest(c.workflow.id, c.item.id), `Replaying the ${label}`)}
          >
            <FlaskConical aria-hidden /> Replay the {label}
          </Button>
        )}
        <a
          href={href("/receipts", { agent: "ml_team_learn" })}
          className="ml-auto inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
        >
          <ReceiptText className="size-3.5" aria-hidden /> Its receipts
        </a>
      </div>
      <p className="text-xs text-muted-foreground">
        Memory Layer's team learning agent reads both workflows and suggests at most three things from {author}'s that you could adopt,
        each quoting their step word for word. Shown only to you; nothing changes until you adopt one.
      </p>
      {blocked && (
        <p className="flex items-start gap-1.5 text-xs text-warn-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> The model is busy: {o.suggest.busy}. Try again when it finishes.
        </p>
      )}
      {run && <RunState run={run} />}
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Start the team learning agent?"
        confirmLabel="Suggest"
        onConfirm={() => {
          setSeen(SEEN_KEY)
          setAsking(false)
          void start()
        }}
      >
        <p>
          It is Claude Code, run on this Mac with <b className="text-foreground">your own Claude Code login</b> (model{" "}
          <b className="text-foreground">{o.suggest.model}</b>) and connected only to memoryd.
        </p>
        <p>
          It reads your “{c.workflow.title}” and {author}'s “{c.item.title}”, masked, and both are{" "}
          <b className="text-foreground">sent to Claude</b> through your login so it can compare them. It reads nothing else.
        </p>
        <p>Every read writes a receipt. memoryd checks each suggestion's quote against their step and drops any that does not match.</p>
        <p className="text-xs">You're asked once on this Mac.</p>
      </ConfirmDialog>
    </div>
  )
}

function RunState({ run }: { run: SuggestRun }) {
  const live = run.state === "running" || run.state === "starting"
  const bad = run.state === "failed" || run.state === "timed_out"
  return (
    <div className="space-y-1 text-xs" aria-live="polite">
      <p className="flex flex-wrap items-center gap-2">
        <Pill tone={live ? "warn" : bad ? "bad" : run.state === "finished" ? "ok" : "muted"} dot>
          {RUN_LABEL[run.state] ?? run.state}
        </Pill>
        <span className="text-muted-foreground">
          {run.started_at && `started ${fmtWhen(run.started_at)}`}
          {run.finished_at && ` · ended ${fmtWhen(run.finished_at)}`}
          {!live && ` · ${plural(run.accepted, "suggestion")} accepted`}
          {run.model ? ` · ${run.model}` : run.driver ? ` · ${run.driver}` : ""}
        </span>
      </p>
      {run.error && (
        <p className="flex items-start gap-1.5 text-bad-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {run.error}
        </p>
      )}
      {run.dropped.length > 0 && (
        <div>
          <p className="text-muted-foreground">memoryd dropped {plural(run.dropped.length, "suggestion")}:</p>
          <ul className="ml-4 list-disc space-y-0.5">
            {run.dropped.map((d, i) => (
              <li key={i}>
                {d.their_step != null && <span className="text-muted-foreground">Their step {d.their_step}: </span>}
                {d.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

function SuggestionCard({ s, workflowTitle, onChanged }: { s: Suggestion; workflowTitle: string; onChanged: () => void }) {
  const { online } = useConnection()
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const author = s.author_name ?? "your teammate"
  const note = `Adopted from ${author}'s "${s.item_title ?? "workflow"}": ${s.what}`
  const adopted = s.state === "adopted"
  const adopt = async () => {
    setBusy(true)
    await runAction(() => api.adoptSuggestion(s.id), "Added to your notes on this workflow. The Maintain agent folds it in on its next cycle.")
    setBusy(false)
    onChanged()
    invalidate("team", "catalog")
  }
  const dismiss = async () => {
    setBusy(true)
    await runAction(() => api.dismissSuggestion(s.id), "Suggestion dismissed")
    setBusy(false)
    onChanged()
    invalidate("team")
  }
  return (
    <article className={cn("space-y-1.5 rounded-md border p-2.5 text-[12.5px]", adopted ? "bg-muted/40" : "bg-card")} aria-label={`Suggestion: ${s.what}`}>
      <blockquote className="border-l-2 pl-2 text-xs text-muted-foreground italic">
        “{s.quote}”
        <footer className="mt-0.5 not-italic">
          {author}'s step {s.their_step}
          {s.their_step_name && `, ${s.their_step_name}`}
        </footer>
      </blockquote>
      <p className="font-medium">{s.what}</p>
      <p className="text-xs text-muted-foreground">{s.why}</p>
      <p className="text-xs">
        <span className="text-muted-foreground">Your step: </span>
        {s.your_step != null ? `${s.your_step}. ${s.your_step_name ?? ""}` : "New step"}
      </p>
      {adopted ? (
        <div className="space-y-1">
          <Pill tone="ok" dot>
            Adopted {fmtWhenDay(s.adopted_at)}
          </Pill>
          {s.note && <p className="text-xs text-muted-foreground">Added to your notes: {s.note}</p>}
        </div>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          <Button size="xs" disabled={!online || busy} onClick={() => setAsking(true)}>
            <Check aria-hidden /> Adopt
          </Button>
          <Button size="xs" variant="ghost" disabled={!online || busy} onClick={dismiss}>
            <X aria-hidden /> Dismiss
          </Button>
        </div>
      )}
      <ConfirmDialog open={asking} onOpenChange={setAsking} title="Adopt this suggestion?" confirmLabel="Adopt" onConfirm={() => void adopt()}>
        <p>A suggestion changes nothing by itself. Adopting appends this line to your notes on “{workflowTitle}”:</p>
        <blockquote className="rounded-md bg-muted/60 px-2 py-1.5 text-xs text-foreground">{note}</blockquote>
        <p>
          The Maintain agent folds your notes into the workflow on its next cycle, the same as a correction you type yourself. Nothing
          else changes.
        </p>
      </ConfirmDialog>
    </article>
  )
}
