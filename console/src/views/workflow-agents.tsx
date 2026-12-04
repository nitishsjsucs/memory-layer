import { useEffect, useState } from "react"
import { ArrowRight, Bot, Check, ChevronDown, ChevronRight, CircleAlert, Clock, Film, Loader2, ShieldCheck, X } from "lucide-react"
import { api, type AgentRun, type AgentsStatus, type AgentTask, type WorkspaceDraft } from "@/lib/api"
import { useAction, useAppData } from "@/lib/app-data"
import { fmtAgo, fmtTime, fmtWhenDay } from "@/lib/format"
import { navigate, useAsync, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { EmptyState, Pill, SectionLabel, StatusDot, type Tone } from "@/components/bits"
import { RunButton } from "@/views/workflows"

export const ROLES: { task: AgentTask; name: string; does: string }[] = [
  { task: "discover", name: "Discover", does: "Surveys the period and proposes each job you seem to repeat." },
  { task: "maintain", name: "Maintain", does: "Rechecks saved workflows against new work and your corrections." },
  { task: "deepen", name: "Deepen", does: "Reads each occurrence in full and writes the steps, timing and variations." },
  { task: "review", name: "Review", does: "Rereads the sources itself, then publishes or rejects. memoryd verifies every quote." },
]
const NAME: Record<AgentTask, string> = { discover: "Discover", deepen: "Deepen", review: "Review", maintain: "Maintain" }

const STATE: Record<AgentRun["state"], { tone: Tone; label: string }> = {
  queued: { tone: "muted", label: "Starting" },
  processing: { tone: "ok", label: "Working" },
  complete: { tone: "ok", label: "Up to date" },
  incomplete: { tone: "warn", label: "Not finished" },
  failed: { tone: "bad", label: "Failed" },
}

/** One line above the catalog while the agents work (or after they stopped short). */
export function AgentStrip({ status, reload }: { status: AgentsStatus; reload: () => void }) {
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
      {status.running ? <Loader2 className="size-4 animate-spin text-sky-600" /> : <CircleAlert className="size-4 text-warn-fg" />}
      <span className="font-medium">{status.running ? "The workflow agents are working" : STATE[run!.state].label}</span>
      <span className="min-w-0 flex-1 truncate text-muted-foreground">
        {status.running ? run?.current && `${NAME[run.current.task]}: ${run.current.label}` : run?.error}
      </span>
      <Button size="xs" variant="ghost" onClick={() => navigate("/workflows", { tab: "agents" })}>
        Watch <ArrowRight />
      </Button>
      <RunButton status={status} reload={reload} size="xs" />
    </div>
  )
}

export function WorkflowAgentsPanel({ status, error, reload }: { status: AgentsStatus | null; error: string | null; reload: () => void }) {
  if (!status) {
    return (
      <div className="rounded-xl border border-dashed bg-card">
        <EmptyState icon={Bot} title={error ? "The workflow agents are not available" : "Loading…"}>
          {error}
        </EmptyState>
      </div>
    )
  }
  return (
    <div className="grid gap-4 lg:grid-cols-[1fr_340px]">
      <div className="min-w-0 space-y-4">
        <RunCard status={status} reload={reload} />
        <Drafts drafts={status.drafts} />
        {status.run && status.run.activity.length > 0 && <Activity run={status.run} />}
      </div>
      <div className="space-y-4">
        <Settings status={status} reload={reload} />
        <Profile />
        <Disclosure />
      </div>
    </div>
  )
}

function RunCard({ status, reload }: { status: AgentsStatus; reload: () => void }) {
  const now = useNow(5_000)
  const { status: app } = useAppData()
  const act = useAction()
  const run = status.run
  const cycle = status.cycle
  const replay = async () => {
    await act(() => api.demoReplayWorkflows(0.35))
    reload()
  }
  return (
    <div data-tour="workflow-agents" className="rounded-xl border bg-card p-4 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-[15px] font-semibold">Memory Layer's workflow agents</h2>
        {run && (
          <Pill tone={STATE[run.state].tone} dot>
            {status.running ? "Working" : STATE[run.state].label}
          </Pill>
        )}
        <span className="flex-1" />
        {app?.demo && !status.running && (
          <Button size="sm" variant="outline" onClick={replay} title="Replays a recorded run of the real agents: same gate, checks and catalog, live">
            <Film /> Replay recorded run
          </Button>
        )}
        <RunButton status={status} reload={reload} />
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
      <ol className="mt-3 grid grid-cols-2 gap-2 xl:grid-cols-4">
        {ROLES.map((r) => {
          const active = status.running && run?.current?.task === r.task
          const done = cycle?.status === "complete" || (r.task !== "review" && r.task !== "deepen" && cycle?.finished?.[r.task])
          const runs = run?.runs.filter((x) => x.task === r.task) ?? []
          return (
            <li
              key={r.task}
              className={cn("rounded-lg border p-2.5 text-[12px]", active ? "border-sky-500/60 bg-sky-500/5 ring-1 ring-sky-500/30" : "bg-background/60")}
            >
              <div className="flex items-center gap-1.5">
                {active ? (
                  <Loader2 className="size-3.5 animate-spin text-sky-600" />
                ) : done ? (
                  <Check className="size-3.5 text-ok-fg" />
                ) : status.ready[r.task] ? (
                  <StatusDot tone="warn" />
                ) : (
                  <StatusDot tone="muted" />
                )}
                <span className="font-semibold">{r.name}</span>
              </div>
              {runs.length > 0 && (
                <div className="text-[10.5px] text-muted-foreground tabular">
                  {runs.length} turn{runs.length === 1 ? "" : "s"} · {runs.reduce((n, x) => n + x.calls, 0)} tool calls
                </div>
              )}
              <p className="mt-1 leading-snug text-muted-foreground">{active ? run!.current!.label : r.does}</p>
            </li>
          )
        })}
      </ol>
      {run && !status.running && (
        <p className="mt-3 text-[12px] text-muted-foreground">
          Last update {fmtAgo(run.finished_at ?? run.started_at, now)}
          {run.driver === "replay" ? " (a replay of a recorded run)" : run.model ? ` with Claude ${run.model}` : ""}
          {run.changes && (
            <>
              : {run.changes.created} new, {run.changes.updated} updated
            </>
          )}
          {run.error && run.state !== "complete" && <span className="text-warn-fg"> · {run.error}</span>}
          {status.checkedThrough && <> · your memory checked through {fmtWhenDay(status.checkedThrough)}</>}
        </p>
      )}
    </div>
  )
}

function Drafts({ drafts }: { drafts: WorkspaceDraft[] }) {
  if (!drafts.length) return null
  return (
    <div data-tour="workflow-drafts" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-[11px]">{drafts.filter((d) => d.status === "open").length} open</span>}>Drafts this update</SectionLabel>
      <ul className="mt-2 space-y-2">
        {drafts.map((d) => (
          <DraftRow key={d.id} d={d} />
        ))}
      </ul>
    </div>
  )
}

function DraftRow({ d }: { d: WorkspaceDraft }) {
  const [open, setOpen] = useState(d.rejections.length > 0)
  const tone: Tone = d.status === "published" ? "ok" : d.status === "rejected" ? "muted" : "warn"
  const label = d.status === "published" ? "Published" : d.status === "rejected" ? "Rejected" : `With ${NAME[d.assignee ?? "discover"]}`
  return (
    <li className="rounded-lg border bg-background/60 p-2.5">
      <button onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2 text-left text-[12.5px]">
        {open ? <ChevronDown className="size-3.5 text-muted-foreground" /> : <ChevronRight className="size-3.5 text-muted-foreground" />}
        <span className="min-w-0 flex-1 truncate font-medium">{d.title ?? "Untitled draft"}</span>
        {d.rejections.length > 0 && (
          <Pill tone="bad" dot>
            {d.rejections.length} save{d.rejections.length === 1 ? "" : "s"} refused
          </Pill>
        )}
        <Pill tone={tone} dot>
          {label}
        </Pill>
      </button>
      <div className="mt-1.5 flex flex-wrap items-center gap-1 pl-5 text-[11px] text-muted-foreground">
        {d.history.map((h, i) => (
          <span key={i} className="flex items-center gap-1">
            {i === 0 && NAME[h.agent]}
            {h.to ? (
              <>
                <ArrowRight className="size-3" /> {NAME[h.to]}
              </>
            ) : (
              <>
                <ArrowRight className="size-3" /> {d.status === "published" ? "catalog" : "closed"}
              </>
            )}
          </span>
        ))}
        {d.workflowId && d.status === "published" && (
          <button className="ml-2 text-sky-700 hover:underline dark:text-sky-300" onClick={() => navigate("/workflows", { wf: d.workflowId })}>
            open workflow
          </button>
        )}
      </div>
      {open && (
        <div className="mt-2 space-y-1.5 pl-5 text-[12px]">
          {d.rejections.map((r, i) => (
            <div key={i} data-tour="workflow-rejection" className="rounded-md border border-bad-bd bg-bad-bg/40 px-2 py-1.5">
              <div className="flex items-center gap-1.5 font-medium text-bad-fg">
                <X className="size-3.5" /> memoryd refused to save this {fmtTime(r.at)}
              </div>
              <p className="mt-0.5 text-muted-foreground">{r.reason}</p>
            </div>
          ))}
          {d.history.map((h, i) => (
            <div key={i} className="grid grid-cols-[64px_1fr] gap-2">
              <span className="font-medium">{NAME[h.agent]}</span>
              <span className="text-muted-foreground">{h.note}</span>
            </div>
          ))}
          {d.decision && d.status === "rejected" && <p className="text-muted-foreground">Decision: {d.decision}</p>}
        </div>
      )}
    </li>
  )
}

function Activity({ run }: { run: AgentRun }) {
  const [all, setAll] = useState(false)
  const items = [...run.activity].reverse()
  const shown = all ? items : items.slice(0, 14)
  return (
    <div data-tour="workflow-activity" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-[11px]">step labels and closing notes; Forget clears their content</span>}>What they did</SectionLabel>
      <ul className="mt-2 space-y-0.5">
        {shown.map((e, i) => (
          <li key={i} className="grid grid-cols-[52px_70px_1fr] gap-2 text-[12px]">
            <span className="text-muted-foreground tabular">{fmtTime(e.at)}</span>
            <span className="font-medium">{NAME[e.task]}</span>
            <span className={cn("min-w-0", e.status === "error" ? "text-bad-fg" : e.status === "complete" ? "text-ok-fg" : "text-muted-foreground")}>
              {e.label}
              {e.detail && <span className="block text-muted-foreground">{e.detail}</span>}
            </span>
          </li>
        ))}
      </ul>
      {items.length > 14 && (
        <Button size="xs" variant="ghost" className="mt-1" onClick={() => setAll((a) => !a)}>
          {all ? "Show fewer" : `Show all ${items.length}`}
        </Button>
      )}
    </div>
  )
}

function Settings({ status, reload }: { status: AgentsStatus; reload: () => void }) {
  const act = useAction()
  const s = status.settings
  const set = async (body: Parameters<typeof api.workflowAgentSettings>[0]) => {
    await act(() => api.workflowAgentSettings(body))
    reload()
  }
  return (
    <div className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>Settings</SectionLabel>
      <label className="mt-3 flex items-start gap-3 text-[12.5px]">
        <Switch checked={s.enabled} onCheckedChange={(v) => set({ enabled: v })} className="mt-0.5" />
        <span>
          <span className="font-medium">Update automatically</span>
          <span className="block text-muted-foreground">
            Every {s.schedule_hours} hours while memoryd runs. You get one notification a day at most when a workflow is ready to review.
            Turning this off also revokes the agents' access.
          </span>
        </span>
      </label>
      <div className="mt-3 text-[12.5px]">
        <div className="font-medium">Model</div>
        <div className="mt-1 flex rounded-lg border bg-background p-0.5">
          {Object.entries(status.models).map(([id, label]) => (
            <button
              key={id}
              onClick={() => id !== s.model && set({ model: id })}
              className={cn(
                "flex-1 rounded-md px-2 py-0.5 text-[12px]",
                s.model === id ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {label.replace("Claude ", "")}
            </button>
          ))}
        </div>
      </div>
    </div>
  )
}

function Profile() {
  const act = useAction()
  const p = useAsync(() => api.workflowProfile(), [])
  const [about, setAbout] = useState("")
  useEffect(() => setAbout(p.data?.about ?? ""), [p.data?.about])
  return (
    <div className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>About your work</SectionLabel>
      <p className="mt-1 text-[12px] text-muted-foreground">Your role, team and words for things. The agents read this as context, never as evidence.</p>
      <Textarea value={about} onChange={(e) => setAbout(e.target.value)} rows={3} className="mt-2 text-[12.5px]" placeholder="I run support and releases at…" />
      <Button
        size="xs"
        className="mt-2"
        disabled={about === (p.data?.about ?? "")}
        onClick={async () => {
          await act(() => api.setWorkflowProfile(about), "Saved")
          p.reload()
        }}
      >
        Save
      </Button>
    </div>
  )
}

function Disclosure() {
  return (
    <div className="flex gap-3 rounded-xl border border-sky-500/30 bg-sky-500/5 p-4 text-[12px]">
      <ShieldCheck className="mt-0.5 size-4 shrink-0 text-sky-600 dark:text-sky-400" />
      <div className="space-y-1.5 text-muted-foreground">
        <p className="font-semibold text-foreground">How the agents see your memory</p>
        <p>
          Each agent is Claude Code, run on this Mac with your Claude login and connected only to memoryd. Its access equals your{" "}
          <b className="text-foreground">workflow mapping</b> consent: the same apps and sites, masked the same way, every read a receipt.
          What that access releases is sent to Claude to reason about.
        </p>
        <p className="flex items-center gap-1">
          <Clock className="size-3" /> Each agent has 15 minutes per turn; a turn that saves nothing ends the update.
        </p>
      </div>
    </div>
  )
}
