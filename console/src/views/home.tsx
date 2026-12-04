// Home, the first screen: what needs the owner, what their agents got today, and whether Memory Layer is working.
// One read (GET /v1/home), refetched only when the status poll says something it depends on changed.
import { useState, type ReactNode } from "react"
import {
  ArrowRight,
  Bot,
  CircleAlert,
  Eraser,
  FileWarning,
  HandHelping,
  Inbox,
  ListChecks,
  Loader2,
  MessageCircleQuestion,
  PencilLine,
  Repeat,
  type LucideIcon,
} from "lucide-react"
import { api, type AgentToday, type HomeSummary, type HomeWorkflow } from "@/lib/api"
import { hasSeen, setSeen } from "@/lib/ack"
import { useAppState, useConnection, useLocked } from "@/lib/app-data"
import { fmtAgo, fmtNumber, fmtTime, fmtWhen, purposeLabel, toolCount, toolLabel } from "@/lib/format"
import { href, useAsync, useNow } from "@/lib/hooks"
import type { Topic } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { AgentAvatar, DecisionBadge, EmptyState, PageHeader, Pill, SectionLabel, StatusDot, type Tone } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { RunButton } from "@/views/workflows/run-button"
import { markerLines } from "@/views/workflows/markers"

/** Everything Home shows can change with these; nothing else makes it fetch again. */
const HOME_TOPICS: Topic[] = ["consent", "receipt", "catalog", "routine", "agents", "forget"]

export function HomeView() {
  const { online } = useConnection()
  const home = useAsync(() => api.home(), [], { enabled: online, refreshOn: HOME_TOPICS })
  const h = home.data
  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1100px] space-y-6">
        <PageHeader
          title="Home"
          description="What needs you, what your agents got from your memory today, and whether Memory Layer is working."
          actions={<StaleNote state={home} />}
        />
        {!h ? (
          <div className="rounded-xl border bg-card">
            {home.error ? (
              <ErrorBlock title="Home could not be loaded" error={home.error} onRetry={home.reload} />
            ) : online ? (
              <LoadingRows rows={4} label="Loading Home" />
            ) : (
              <EmptyState icon={Inbox} title="Waiting for memoryd" />
            )}
          </div>
        ) : (
          <>
            <NeedsYou n={h.needs_you} />
            <AgentsToday agents={h.agents_today} since={h.today_from} />
          </>
        )}
        <Working h={h} />
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ what needs you */

function seenKey(w: HomeWorkflow) {
  return `workflow.${w.id}.${w.at ?? ""}`
}

function NeedsYou({ n }: { n: HomeSummary["needs_you"] }) {
  const now = useNow(30_000)
  // Notes about a workflow that needs no review can be dismissed on this Mac; one that needs review stays until reviewed.
  const [, redraw] = useState(0)
  const dismissable = (w: HomeWorkflow) => w.reviewStatus !== "unreviewed"
  const evidence = n.evidence.items.filter((w) => !(dismissable(w) && hasSeen(seenKey(w))))
  const evidenceCount = n.evidence.count - (n.evidence.items.length - evidence.length)
  const reviewNext = n.changed.items[0] ?? n.evidence.items.find((w) => w.reviewStatus === "unreviewed") ?? n.unreviewed.items[0]
  const locked = useLocked()

  const groups: { key: string; count: number; quiet: string; node: ReactNode; wide?: boolean }[] = [
    {
      // First while memoryd is locked: nothing else on this list can move until the file is fixed. From the status, so
      // it appears and clears with memoryd's `policy` event, without waiting for Home to refetch.
      key: "policy",
      count: locked ? 1 : 0,
      quiet: "your policy file is valid",
      wide: true,
      node: locked && (
        <Group
          icon={FileWarning}
          tone="bad"
          title="Fix your policy file"
          explain="It has an error, so nothing is shared with your agents, nothing new is stored, and Memory Layer's own agents do not start. Once the file is valid, everything resumes by itself."
        >
          <li className="[overflow-wrap:anywhere]">{locked.error ?? "It could not be read."}</li>
          <li className="font-mono text-xs text-muted-foreground [overflow-wrap:anywhere]">{locked.path}</li>
        </Group>
      ),
    },
    {
      key: "consent",
      count: n.consent.count,
      quiet: "no agent is waiting for a decision",
      node: (
        <Group
          icon={HandHelping}
          tone="warn"
          title={n.consent.count === 1 ? "An agent is asking for access" : "Agents are asking for access"}
          count={n.consent.count}
          explain="An agent asked to read memory it has no permission for. It waits until you allow or deny it."
          action={
            <Button size="xs" variant="ghost" asChild>
              <a href={href("/agents", { view: "requests" })}>
                All requests <ArrowRight aria-hidden />
              </a>
            </Button>
          }
        >
          {n.consent.items.map((c) => (
            <ItemLink key={c.id} to={href("/agents", { agent: c.client_id, request: c.id })} label={`Decide: ${c.agent_name} asks for ${purposeLabel(c.purpose)}`}>
              <b className="font-medium">{c.agent_name}</b> asks for <b className="font-medium">{purposeLabel(c.purpose)}</b>
              <span className="text-muted-foreground"> · {fmtAgo(c.requested_at, now)}</span>
            </ItemLink>
          ))}
        </Group>
      ),
    },
    {
      key: "changed",
      count: n.changed.count,
      quiet: "no workflow changed since you reviewed it",
      node: (
        <Group
          icon={PencilLine}
          tone="warn"
          title="Changed since you reviewed them"
          count={n.changed.count}
          explain="The workflow agents rewrote these after you marked them reviewed. They are not shared with your agents until you review them again."
        >
          {n.changed.items.map((w) => (
            <WorkflowItem key={w.id} w={w} />
          ))}
        </Group>
      ),
    },
    {
      key: "evidence",
      count: evidenceCount,
      quiet: "nothing changed by Forget or retention",
      node: (
        <Group
          icon={Eraser}
          title="Changed by Forget, an exclusion or retention"
          count={evidenceCount}
          explain="Memory these workflows cited is gone, so their quotes, and any text that repeated it, went too."
        >
          {evidence.map((w) => (
            <li key={w.id} className="flex items-start gap-2">
              <div className="min-w-0 flex-1">
                <a href={href("/workflows", { wf: w.id, review: w.reviewStatus === "unreviewed" ? "1" : null })} className="item-link">
                  <span className="font-medium">{w.title}</span>
                </a>
                {markerLines(w).map((l) => (
                  <p key={l} className="text-xs text-muted-foreground">
                    {l}
                  </p>
                ))}
              </div>
              {dismissable(w) && (
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => {
                    setSeen(seenKey(w))
                    redraw((x) => x + 1)
                  }}
                  aria-label={`Dismiss the note about ${w.title}`}
                >
                  Got it
                </Button>
              )}
            </li>
          ))}
        </Group>
      ),
    },
    {
      key: "unreviewed",
      count: n.unreviewed.count,
      quiet: "every workflow is reviewed",
      node: (
        <Group
          icon={ListChecks}
          title={n.unreviewed.count === 1 ? "A workflow to review" : "Workflows to review"}
          count={n.unreviewed.count}
          explain="New workflows the agents mapped. None is shared with any of your agents until you read it and mark it reviewed."
        >
          {n.unreviewed.items.map((w) => (
            <WorkflowItem key={w.id} w={w} />
          ))}
        </Group>
      ),
    },
    {
      key: "questions",
      count: n.questions.count,
      quiet: "no open questions from the workflow agents",
      node: (
        <Group
          icon={MessageCircleQuestion}
          title="Questions from the workflow agents"
          count={n.questions.count}
          explain={`Things the agents could not tell from your memory, on ${n.questions.workflows} ${n.questions.workflows === 1 ? "workflow" : "workflows"}. Your answers are used on their next update.`}
        >
          {n.questions.items.map((q) => (
            <ItemLink key={q.id} to={href("/workflows", { wf: q.id, focus: "questions" })} label={`Answer questions on ${q.title}`}>
              <span className="font-medium">{q.title}</span>
              <span className="text-muted-foreground"> · {q.count === 1 ? "1 question" : `${q.count} questions`}</span>
              <span className="mt-0.5 block truncate text-xs text-muted-foreground">“{q.first}”</span>
            </ItemLink>
          ))}
        </Group>
      ),
    },
  ]
  const busy = groups.filter((g) => g.count > 0)
  const quiet = groups.filter((g) => g.count === 0)
  return (
    <section aria-labelledby="home-needs" className="space-y-2">
      <SectionLabel
        right={
          reviewNext ? (
            <Button size="xs" asChild>
              <a href={href("/workflows", { wf: reviewNext.id, review: "1" })}>
                Review next workflow <ArrowRight aria-hidden />
              </a>
            </Button>
          ) : null
        }
      >
        <span id="home-needs">What needs you</span>
      </SectionLabel>
      {busy.length === 0 ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState
            icon={Inbox}
            title="Nothing needs you right now"
            action={
              <Button size="sm" variant="outline" asChild>
                <a href={href("/workflows")}>See your workflows</a>
              </Button>
            }
          >
            No agent is waiting for a decision, and every workflow is reviewed.
          </EmptyState>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 @2xl/main:grid-cols-2">
          {busy.map((g) => (
            <div key={g.key} className={cn("min-w-0", g.wide && "@2xl/main:col-span-2")}>
              {g.node}
            </div>
          ))}
        </div>
      )}
      {busy.length > 0 && quiet.length > 0 && (
        <p className="text-xs text-muted-foreground">Also checked: {quiet.map((g) => g.quiet).join(" · ")}.</p>
      )}
    </section>
  )
}

function Group({
  icon: Icon,
  title,
  count,
  explain,
  children,
  action,
  tone,
}: {
  icon: LucideIcon
  title: string
  /** Shown beside the title; none for a group that is one state rather than a list (the policy file). */
  count?: number
  explain: string
  children: ReactNode
  action?: ReactNode
  tone?: Tone
}) {
  return (
    <div
      className={cn(
        "h-full rounded-xl border bg-card p-4 shadow-xs",
        tone === "warn" && "border-warn-bd",
        tone === "bad" && "border-bad-bd bg-bad-bg",
      )}
    >
      <div className="flex items-center gap-2">
        <Icon
          className={cn("size-4 shrink-0", tone === "warn" ? "text-warn-fg" : tone === "bad" ? "text-bad-fg" : "text-muted-foreground")}
          aria-hidden
        />
        <h3 className="min-w-0 flex-1 text-[13.5px] font-semibold">{title}</h3>
        {count != null && <span className="text-lg leading-none font-semibold tabular">{fmtNumber(count)}</span>}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">{explain}</p>
      <ul className="mt-2.5 space-y-2 text-[12.5px]">{children}</ul>
      {action && <div className="mt-2 flex justify-end">{action}</div>}
    </div>
  )
}

function ItemLink({ to, label, children }: { to: string; label: string; children: ReactNode }) {
  return (
    <li>
      <a href={to} aria-label={label} className="item-link block">
        {children}
      </a>
    </li>
  )
}

function WorkflowItem({ w }: { w: HomeWorkflow }) {
  return (
    <ItemLink to={href("/workflows", { wf: w.id, review: "1" })} label={`Review ${w.title}`}>
      <span className="font-medium">{w.title}</span>
      {w.reviewReset?.reason === "changed" && <span className="text-muted-foreground"> · {w.reviewReset.note}</span>}
    </ItemLink>
  )
}

/* ------------------------------------------------------------------ what your agents got */

function AgentsToday({ agents, since }: { agents: AgentToday[]; since: string }) {
  const now = useNow(30_000)
  return (
    <section aria-labelledby="home-agents" className="space-y-2">
      <SectionLabel right={<span className="text-xs">since {fmtTime(since)} today · your agents only</span>}>
        <span id="home-agents">What your agents got today</span>
      </SectionLabel>
      <div className="overflow-hidden rounded-xl border bg-card shadow-xs">
        {agents.length === 0 ? (
          <EmptyState
            icon={Bot}
            title="No agents connected yet"
            action={
              <Button size="sm" variant="outline" asChild>
                <a href={href("/agents", { connect: "1" })}>Connect an agent</a>
              </Button>
            }
          >
            Connect Claude Code, Cursor or Claude Desktop. Each one can read only what you allow.
          </EmptyState>
        ) : (
          <ul className="divide-y">
            {agents.map((a) => (
              <AgentRow key={a.id} a={a} now={now} />
            ))}
          </ul>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        Memory Layer's own workflow agents are not counted here; their reads are on{" "}
        <a href={href("/workflows", { tab: "agents" })} className="item-link underline">
          Workflows
        </a>{" "}
        and in{" "}
        <a href={href("/receipts")} className="item-link underline">
          Receipts
        </a>
        .
      </p>
    </section>
  )
}

function AgentRow({ a, now }: { a: AgentToday; now: number }) {
  const tools = Object.entries(a.tools).sort((x, y) => y[1] - x[1])
  return (
    <li className="grid grid-cols-1 gap-x-4 gap-y-1.5 px-4 py-3 text-[12.5px] @2xl/main:grid-cols-[200px_1fr_auto] @2xl/main:items-center">
      <div className="flex min-w-0 items-center gap-2.5">
        <AgentAvatar name={a.name} revoked={a.status === "revoked"} />
        <div className="min-w-0">
          <p className="truncate font-semibold">{a.id === "unknown" ? "Unrecognised token" : a.name}</p>
          {a.status !== "active" && <Pill tone="muted">{a.status === "revoked" ? "Revoked" : "Not connected"}</Pill>}
        </div>
      </div>
      <div className="min-w-0">
        {a.requests === 0 ? (
          <p className="text-muted-foreground">No requests today.</p>
        ) : (
          <>
            <p>
              <b className="font-semibold tabular">{a.requests}</b> {a.requests === 1 ? "request" : "requests"}:{" "}
              {tools.map(([t, n]) => toolCount(t, n)).join(", ")}.{" "}
              <span className={cn(a.released ? "" : "text-muted-foreground")}>
                {a.released ? `${fmtNumber(a.released)} ${a.released === 1 ? "item" : "items"} released` : "Nothing released"}
              </span>
              {a.refused > 0 && <span className="text-bad-fg"> · {a.refused} refused</span>}
              {a.asked > 0 && <span className="text-warn-fg"> · asked you {a.asked === 1 ? "once" : `${a.asked} times`}</span>}
            </p>
            {a.last && (
              <p className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                Last: <DecisionBadge decision={a.last.decision} /> {toolLabel(a.last.tool)}
                {a.last.purpose ? ` for ${purposeLabel(a.last.purpose)}` : ""} · {fmtWhen(a.last.ts)} ({fmtAgo(a.last.ts, now)})
              </p>
            )}
          </>
        )}
      </div>
      <div className="flex gap-1.5">
        <Button size="xs" variant="outline" asChild>
          <a href={href("/receipts", { agent: a.id })} aria-label={`${a.name}'s receipts`}>
            Receipts
          </a>
        </Button>
        {a.status !== "unknown" && (
          <Button size="xs" variant="ghost" asChild>
            <a href={href("/agents", { agent: a.id })} aria-label={`Open ${a.name}`}>
              Open <ArrowRight aria-hidden />
            </a>
          </Button>
        )}
      </div>
    </li>
  )
}

/* ------------------------------------------------------------------ is it working */

function Working({ h }: { h: HomeSummary | null }) {
  const now = useNow(15_000)
  const { online, error } = useConnection()
  const paused = useAppState((s) => !!s.status?.paused)
  const pausedUntil = useAppState((s) => s.status?.paused_until ?? null)
  const captureOk = useAppState((s) => s.status?.capture.ok ?? false)
  const captureError = useAppState((s) => s.status?.capture.error ?? null)
  const screen = useAppState((s) => !!s.status?.capture.recording?.screen)
  const audio = useAppState((s) => !!s.status?.capture.recording?.audio)
  const moments = useAppState((s) => s.status?.index.moments ?? null)
  const lastIngest = useAppState((s) => s.status?.index.last_ingest ?? null)
  const first = useAppState((s) => s.status?.index.first ?? null)
  const locked = useLocked()
  const wf = h?.workflows
  const run = wf?.last_run

  const capture: [Tone, string, string] = !online
    ? ["bad", "Not connected", error ? "memoryd is not reachable, so nothing is being recorded or answered." : "Connecting…"]
    : paused
      ? ["warn", "Paused", pausedUntil ? `Recording stops and agents are refused until ${fmtTime(pausedUntil)}.` : "Recording stops and agents are refused until you resume."]
      : !captureOk
        ? ["warn", "Capture service unreachable", captureError ?? "Nothing new is being recorded."]
        : ["ok", "Recording", `${[screen && "screen", audio && "audio"].filter(Boolean).join(" and ") || "nothing"} on this Mac.`]

  const memory: [Tone, string, string] = moments == null
    ? ["muted", "—", ""]
    : locked
      ? ["bad", `${fmtNumber(moments)} moments, none new`, "Nothing new is stored until your policy file is fixed; what is captured meanwhile is stored then."]
      : [moments ? "ok" : "muted", `${fmtNumber(moments)} moments`, `${first ? `Since ${fmtWhen(first)}. ` : ""}Checked for new ones ${fmtAgo(lastIngest, now)}.`]

  let agents: [Tone, string, ReactNode]
  if (!wf) agents = ["muted", "—", ""]
  else if (locked) agents = ["bad", "Stopped", "They do not start until your policy file is fixed."]
  else if (wf.running) agents = ["ok", "Updating now", <a href={href("/workflows", { tab: "agents" })} className="item-link">Watch them work</a>]
  else if (!run) agents = ["muted", "Not started", "They have not mapped your work yet."]
  else if (run.state === "failed" || run.state === "incomplete")
    agents = ["warn", run.state === "failed" ? "Last update failed" : "Last update stopped short", run.error ?? `${fmtAgo(run.finished_at, now)}.`]
  else
    agents = [
      "ok",
      `Updated ${fmtAgo(run.finished_at ?? run.started_at, now)}`,
      run.changes ? `${run.changes.created} new, ${run.changes.updated} updated. ${wf.enabled ? `Next update within ${wf.schedule_hours} h.` : "Updates run when you start them."}` : "",
    ]

  return (
    <section aria-labelledby="home-working" className="space-y-2">
      <SectionLabel>
        <span id="home-working">Is it working?</span>
      </SectionLabel>
      <div className="grid grid-cols-1 gap-3 @3xl/main:grid-cols-3 [&>*]:min-w-0">
        <Tile icon={CircleAlert} title="Capture" tone={capture[0]} state={capture[1]} detail={capture[2]} />
        <Tile icon={Inbox} title="Memory" tone={memory[0]} state={memory[1]} detail={memory[2]} />
        <Tile
          icon={Repeat}
          title="Workflow agents"
          tone={agents[0]}
          state={agents[1]}
          detail={agents[2]}
          action={
            wf && !wf.running && !locked && (wf.count === 0 || wf.resumable) ? (
              <RunButton status={{ running: wf.running, resumable: wf.resumable }} startLabel="Map my work" />
            ) : wf?.running ? (
              <Loader2 className="size-4 animate-spin text-sky-600" aria-hidden />
            ) : null
          }
        />
      </div>
      {wf && wf.count === 0 && !wf.running && (
        <p className="text-xs text-muted-foreground">
          Map my work starts Memory Layer's four workflow agents. They read your memory through the same checks as any agent, write
          down the jobs you repeat, and save only what they can quote word for word. You are shown what is sent where before they
          start.
        </p>
      )}
    </section>
  )
}

function Tile({
  icon: Icon,
  title,
  tone,
  state,
  detail,
  action,
}: {
  icon: LucideIcon
  title: string
  tone: Tone
  state: string
  detail: ReactNode
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col rounded-xl border bg-card p-4 shadow-xs">
      <div className="flex items-center gap-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">
        <Icon className="size-3.5" aria-hidden /> {title}
      </div>
      <p className="mt-2 flex items-center gap-2 text-[14px] font-semibold">
        <StatusDot tone={tone} /> {state}
      </p>
      {detail && <div className="mt-0.5 text-xs text-muted-foreground">{detail}</div>}
      {action && <div className="mt-3">{action}</div>}
    </div>
  )
}
