// The "Workflow agents" tab: what Memory Layer's own four agents are doing, their drafts, settings and disclosure.
import { memo, useState } from "react"
import { ArrowRight, Bot, Check, ChevronDown, ChevronRight, CircleAlert, Clock, Film, Loader2, ShieldCheck, X } from "lucide-react"
import { api, sampleRunLabel, type WorkflowAgentRun, type WorkflowAgentSettings, type WorkflowAgentsStatus, type WorkspaceDraft } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtTime, fmtWhenDay } from "@/lib/format"
import { navigate, useAsync, useNow, type AsyncState } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { EmptyState, Pill, SectionLabel, StatusDot, type Tone } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { plural, ROLES, RUN_STATE, TASK_NAME } from "./labels"
import { budgetText, RunButton, runState, useSendAck, useWorkflowAgentGrant } from "./run-button"

/** One line above the catalog while the agents work (or after they stopped short). */
export function AgentStrip({ status }: { status: WorkflowAgentsStatus }) {
  const run = status.run
  if (!status.running && !(run && (run.state === "incomplete" || run.state === "failed"))) return null
  return (
    <div
      data-tour="workflow-strip"
      className={cn(
        "flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-[12.5px]",
        status.running ? "border-sky-500/40 bg-sky-500/5" : "border-warn-bd bg-warn-bg/40",
      )}
    >
      {status.running ? <Loader2 className="size-4 animate-spin text-sky-600" aria-hidden /> : <CircleAlert className="size-4 text-warn-fg" aria-hidden />}
      <span className="font-medium">{status.running ? "The workflow agents are working" : RUN_STATE[run!.state].label}</span>
      <span className="min-w-0 flex-1 truncate text-muted-foreground">
        {status.running ? run?.current && `${TASK_NAME[run.current.task]}: ${run.current.label}` : run?.error}
      </span>
      <Button size="xs" variant="ghost" onClick={() => navigate("/workflows", { tab: "agents" })}>
        Watch <ArrowRight aria-hidden />
      </Button>
      <RunButton status={runState(status)} size="xs" />
    </div>
  )
}

export function WorkflowAgentsPanel({ agents }: { agents: AsyncState<WorkflowAgentsStatus> }) {
  const { online } = useConnection()
  const status = agents.data
  if (!status) {
    return (
      <div className="rounded-xl border bg-card">
        {agents.error ? (
          <ErrorBlock title="The workflow agents are not available" error={agents.error} onRetry={agents.reload} />
        ) : online ? (
          <LoadingRows rows={4} label="Loading the workflow agents" />
        ) : (
          <EmptyState icon={Bot} title="Waiting for memoryd" />
        )}
      </div>
    )
  }
  return (
    <div className="grid grid-cols-1 gap-4 @3xl/main:grid-cols-[1fr_340px]">
      <div className="min-w-0 space-y-4">
        <RunCard status={status} state={agents} />
        <Drafts drafts={status.drafts} />
        {status.run && status.run.activity.length > 0 && <Activity run={status.run} />}
      </div>
      <div className="space-y-4">
        <Settings settings={status.settings} models={status.models} />
        <Profile />
        <Disclosure />
      </div>
    </div>
  )
}

function RunCard({ status, state }: { status: WorkflowAgentsStatus; state: AsyncState<WorkflowAgentsStatus> }) {
  const now = useNow(5_000)
  const demo = useAppState((s) => !!s.status?.demo)
  const run = status.run
  const cycle = status.cycle
  const replay = async () => {
    await runAction(() => api.demoReplayWorkflows(0.35))
    invalidate("routine")
  }
  // The workflow agents' week is a real recording; the label still comes from the fixture, so it stays right if it changes.
  const label = sampleRunLabel(status.sample ?? { made: "recorded", model: null })
  const model = status.sample?.model
  return (
    <section data-tour="workflow-agents" aria-labelledby="wf-agents-title" className="rounded-xl border bg-card p-4 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="wf-agents-title" className="text-[15px] font-semibold">
          Memory Layer's workflow agents
        </h2>
        {run && (
          <Pill tone={RUN_STATE[run.state].tone} dot>
            {status.running ? "Working" : RUN_STATE[run.state].label}
          </Pill>
        )}
        <StaleNote state={state} />
        <span className="flex-1" />
        {demo && !status.running && (
          <Button
            size="sm"
            variant="outline"
            onClick={replay}
            title={`Replays a ${label} of the real agents${label === "recorded run" && model ? ` (Claude ${model})` : ""}: same gate, checks and catalog, live`}
          >
            <Film aria-hidden /> Replay {label}
          </Button>
        )}
        <RunButton status={runState(status)} />
      </div>
      <p className="mt-1 text-[12.5px] text-muted-foreground">
        Four agents share drafts and hand them to each other. They read your memory only through memoryd, each as its own agent, and can
        save a workflow only when memoryd finds every quote they cite.
        {cycle && (
          <>
            {" "}
            This {cycle.status === "complete" ? "update covered" : "update covers"} {fmtWhenDay(cycle.start)} to {fmtWhenDay(cycle.end)}.
          </>
        )}
      </p>
      <ol className="mt-3 grid grid-cols-2 gap-2 @5xl/main:grid-cols-4">
        {ROLES.map((r) => {
          const active = status.running && run?.current?.task === r.task
          const done = cycle?.status === "complete" || (r.task !== "review" && r.task !== "deepen" && cycle?.finished?.[r.task])
          const runs = run?.runs.filter((x) => x.task === r.task) ?? []
          const stateWord = active ? "working" : done ? "done" : status.ready[r.task] ? "has work waiting" : "idle"
          return (
            <li
              key={r.task}
              aria-current={active ? "step" : undefined}
              className={cn("rounded-lg border p-2.5 text-xs", active ? "border-sky-500/60 bg-sky-500/5 ring-1 ring-sky-500/30" : "bg-background/60")}
            >
              <div className="flex items-center gap-1.5">
                {active ? (
                  <Loader2 className="size-3.5 animate-spin text-sky-600" aria-hidden />
                ) : done ? (
                  <Check className="size-3.5 text-ok-fg" aria-hidden />
                ) : (
                  <StatusDot tone={status.ready[r.task] ? "warn" : "muted"} />
                )}
                <span className="font-semibold">{r.name}</span>
                <span className="sr-only">: {stateWord}</span>
              </div>
              {runs.length > 0 && (
                <div className="text-xs text-muted-foreground tabular">
                  {plural(runs.length, "turn")} · {runs.reduce((n, x) => n + x.calls, 0)} tool calls
                </div>
              )}
              <p className="mt-1 leading-snug text-muted-foreground">{active ? run!.current!.label : r.does}</p>
            </li>
          )
        })}
      </ol>
      {run && !status.running && (
        <p className="mt-3 text-xs text-muted-foreground">
          Last update {fmtAgo(run.finished_at ?? run.started_at, now)}
          {run.driver === "replay" ? ` (a replay of a ${sampleRunLabel(status.sample ?? { made: "recorded", model: null })})` : run.model ? ` with Claude ${run.model}` : ""}
          {run.changes && (
            <>
              : {run.changes.created} new, {run.changes.updated} updated
            </>
          )}
          {run.error && run.state !== "complete" && <span className="text-warn-fg"> · {run.error}</span>}
          {status.checkedThrough && <> · your memory checked through {fmtWhenDay(status.checkedThrough)}</>}
        </p>
      )}
    </section>
  )
}

function Drafts({ drafts }: { drafts: WorkspaceDraft[] }) {
  if (!drafts.length) return null
  return (
    <section data-tour="workflow-drafts" aria-label="Drafts this update" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-xs">{drafts.filter((d) => d.status === "open").length} open</span>}>Drafts this update</SectionLabel>
      <ul className="mt-2 space-y-2">
        {drafts.map((d) => (
          <DraftRow key={d.id} d={d} />
        ))}
      </ul>
    </section>
  )
}

const DraftRow = memo(function DraftRow({ d }: { d: WorkspaceDraft }) {
  const [open, setOpen] = useState(d.rejections.length > 0)
  const tone: Tone = d.status === "published" ? "ok" : d.status === "rejected" ? "muted" : "warn"
  const label = d.status === "published" ? "Published" : d.status === "rejected" ? "Rejected" : `With ${TASK_NAME[d.assignee ?? "discover"]}`
  const bodyId = `draft-${d.id}`
  return (
    <li className="rounded-lg border bg-background/60 p-2.5">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls={bodyId}
        className="flex w-full items-center gap-2 rounded-sm text-left text-[12.5px]"
      >
        {open ? <ChevronDown className="size-3.5 text-muted-foreground" aria-hidden /> : <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
        <span className="min-w-0 flex-1 truncate font-medium">{d.title ?? "Untitled draft"}</span>
        {d.rejections.length > 0 && (
          <Pill tone="bad" dot>
            {plural(d.rejections.length, "save")} refused
          </Pill>
        )}
        <Pill tone={tone} dot>
          {label}
        </Pill>
      </button>
      <div className="mt-1.5 flex flex-wrap items-center gap-1 pl-5 text-xs text-muted-foreground">
        <span className="sr-only">Handed on: </span>
        {d.history.map((h, i) => (
          <span key={i} className="flex items-center gap-1">
            {i === 0 && TASK_NAME[h.agent]}
            <ArrowRight className="size-3" aria-label="to" /> {h.to ? TASK_NAME[h.to] : d.status === "published" ? "catalog" : "closed"}
          </span>
        ))}
        {d.workflowId && d.status === "published" && (
          <button
            type="button"
            className="ml-2 rounded-sm text-sky-700 hover:underline dark:text-sky-300"
            onClick={() => navigate("/workflows", { wf: d.workflowId })}
          >
            open workflow
          </button>
        )}
      </div>
      {open && (
        <div id={bodyId} className="mt-2 space-y-1.5 pl-5 text-xs">
          {d.rejections.map((r, i) => (
            <div key={i} data-tour="workflow-rejection" className="rounded-md border border-bad-bd bg-bad-bg/40 px-2 py-1.5">
              <div className="flex items-center gap-1.5 font-medium text-bad-fg">
                <X className="size-3.5" aria-hidden /> memoryd refused to save this {fmtTime(r.at)}
              </div>
              <p className="mt-0.5 text-muted-foreground">{r.reason}</p>
            </div>
          ))}
          {d.history.map((h, i) => (
            <div key={i} className="grid grid-cols-[64px_1fr] gap-2">
              <span className="font-medium">{TASK_NAME[h.agent]}</span>
              <span className="text-muted-foreground">{h.note}</span>
            </div>
          ))}
          {d.decision && d.status === "rejected" && <p className="text-muted-foreground">Decision: {d.decision}</p>}
        </div>
      )}
    </li>
  )
})

function Activity({ run }: { run: WorkflowAgentRun }) {
  const [all, setAll] = useState(false)
  const items = [...run.activity].reverse()
  const shown = all ? items : items.slice(0, 14)
  return (
    <section data-tour="workflow-activity" aria-label="What they did" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-xs">step labels and closing notes; Forget clears their content</span>}>What they did</SectionLabel>
      <ul className="mt-2 space-y-0.5">
        {shown.map((e, i) => (
          <li key={`${e.at}-${i}`} className="grid grid-cols-[52px_70px_1fr] gap-2 text-xs">
            <span className="text-muted-foreground tabular">{fmtTime(e.at)}</span>
            <span className="font-medium">{TASK_NAME[e.task]}</span>
            <span className={cn("min-w-0", e.status === "error" ? "text-bad-fg" : e.status === "complete" ? "text-ok-fg" : "text-muted-foreground")}>
              {e.label}
              {e.detail && <span className="block text-muted-foreground">{e.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
      {items.length > 14 && (
        <Button size="xs" variant="ghost" className="mt-1" onClick={() => setAll((a) => !a)} aria-expanded={all}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </Button>
      )}
    </section>
  )
}

function Settings({ settings: s, models }: { settings: WorkflowAgentSettings; models: Record<string, string> }) {
  const { online } = useConnection()
  const { guard, dialog } = useSendAck()
  const set = async (body: Parameters<typeof api.setWorkflowAgentSettings>[0]) => {
    await runAction(() => api.setWorkflowAgentSettings(body))
    invalidate("routine")
  }
  return (
    <section aria-label="Settings" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>Settings</SectionLabel>
      <div className="mt-3 flex items-start gap-3 text-[12.5px]">
        <Switch
          id="wf-auto"
          checked={s.enabled}
          disabled={!online}
          onCheckedChange={(v) => (v ? guard(() => void set({ enabled: true }), "Turn on") : void set({ enabled: false }))}
          aria-describedby="wf-auto-help"
          className="mt-0.5"
        />
        <span>
          <label htmlFor="wf-auto" className="font-medium">
            Update automatically
          </label>
          <span id="wf-auto-help" className="block text-muted-foreground">
            Every {s.schedule_hours} hours while memoryd runs. You get one notification a day at most when a workflow is ready to review.
            Turning this off also revokes the agents' access.
          </span>
        </span>
      </div>
      <div className="mt-3 text-[12.5px]">
        <div id="wf-model" className="font-medium">
          Model
        </div>
        <ToggleGroup
          type="single"
          size="sm"
          variant="outline"
          value={s.model}
          disabled={!online}
          onValueChange={(v) => v && v !== s.model && void set({ model: v })}
          aria-labelledby="wf-model"
          className="mt-1 w-full"
        >
          {Object.entries(models).map(([id, label]) => (
            <ToggleGroupItem key={id} value={id} className="h-7 flex-1 text-xs">
              {label.replace("Claude ", "")}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
      </div>
      {dialog}
    </section>
  )
}

function Profile() {
  const { online } = useConnection()
  const p = useAsync(() => api.workflowProfile(), [], { enabled: online })
  const saved = p.data?.about ?? ""
  const [draft, setDraft] = useState<string | null>(null)
  const about = draft ?? saved
  const save = async () => {
    const r = await runAction(() => api.setWorkflowProfile(about), "Saved")
    if (r) {
      setDraft(null)
      p.reload()
    }
  }
  return (
    <section aria-labelledby="wf-profile" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<StaleNote state={p} />}>
        <span id="wf-profile">About your work</span>
      </SectionLabel>
      <p className="mt-1 text-xs text-muted-foreground">Your role, team and words for things. The agents read this as context, never as evidence.</p>
      {!p.data && p.error ? (
        <ErrorBlock title="Couldn't load it" error={p.error} onRetry={p.reload} className="py-4" />
      ) : (
        <>
          <Textarea
            value={about}
            onChange={(e) => setDraft(e.target.value)}
            rows={3}
            disabled={!p.data}
            aria-labelledby="wf-profile"
            className="mt-2 text-[12.5px]"
            placeholder={p.data ? "I run support and releases at…" : "Loading…"}
          />
          <Button size="xs" className="mt-2" disabled={!online || draft === null || draft === saved} onClick={save}>
            Save
          </Button>
        </>
      )}
    </section>
  )
}

function Disclosure() {
  const grant = useWorkflowAgentGrant()
  return (
    <section aria-labelledby="wf-disclosure" className="flex gap-3 rounded-xl border border-sky-500/30 bg-sky-500/5 p-4 text-xs">
      <ShieldCheck className="mt-0.5 size-4 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
      <div className="space-y-1.5 text-muted-foreground">
        <p id="wf-disclosure" className="font-semibold text-foreground">
          How the agents see your memory
        </p>
        <p>
          Each agent is Claude Code, run on this Mac with your own Claude Code login and connected only to memoryd. They read the same
          apps and sites as your <b className="text-foreground">workflow mapping</b> consent, masked the same way, with larger budgets
          because they read whole work sessions{grant ? ` (${budgetText(grant)})` : ""}. Every read writes a receipt.
        </p>
        <p>What that access releases is sent to Claude through your login to reason about.</p>
        <p className="flex items-center gap-1">
          <Clock className="size-3" aria-hidden /> Each agent has 15 minutes per turn; a turn that saves nothing ends the update.
        </p>
      </div>
    </section>
  )
}
