import { useEffect, useState, type ReactNode } from "react"
import {
  Archive,
  ArchiveRestore,
  ArrowRight,
  Bot,
  CalendarDays,
  Check,
  ChevronDown,
  ChevronRight,
  Clock,
  Download,
  FileText,
  History,
  Loader2,
  MessageSquareText,
  Pencil,
  Play,
  Quote,
  Repeat,
  Search,
  ShieldCheck,
  Sparkles,
  Square,
  TriangleAlert,
  Workflow as WorkflowIcon,
} from "lucide-react"
import { toast } from "sonner"
import {
  api,
  type AgentsStatus,
  type CatalogWorkflow,
  type GuideDraft,
  type ProcedureKind,
  type QualityGrade,
  type ReviewStatus,
  type SkillDraft,
  type Stage,
  type WorkflowDetail,
  type WorkflowSummary,
} from "@/lib/api"
import { useAction, useAppData } from "@/lib/app-data"
import { fmtAgo, fmtTime, fmtWhen, fmtWhenDay } from "@/lib/format"
import { navigate, useAsync, useDebounced, useNow, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { CopyButton, EmptyState, PageHeader, Pill, SectionLabel, type Tone } from "@/components/bits"
import { AgentStrip, WorkflowAgentsPanel } from "@/views/workflow-agents"
import { WorkflowDayPanel } from "@/views/workflow-day"

type Tab = "catalog" | "agents" | "day"

export function WorkflowsView() {
  const { query } = useRoute()
  const { error: offline } = useAppData()
  const tab: Tab = query.get("tab") === "agents" ? "agents" : query.get("tab") === "day" ? "day" : "catalog"
  const [running, setRunning] = useState(false)
  const agents = useAsync(() => api.workflowAgents(), [], { enabled: !offline, intervalMs: running ? 1500 : 6000 })
  useEffect(() => setRunning(!!agents.data?.running), [agents.data?.running])

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1180px] space-y-4">
        <PageHeader
          title="Workflows"
          description="How you work, as context for your agents: the jobs you repeat, mapped by Memory Layer's workflow agents and checked word for word against your own memory. An outside agent gets a workflow only through the access you gave it."
          actions={
            <div className="flex rounded-lg border bg-card p-0.5 text-[12.5px]">
              {(
                [
                  ["catalog", "Workflows", Repeat],
                  ["agents", "Workflow agents", Bot],
                  ["day", "A day", CalendarDays],
                ] as const
              ).map(([id, label, Icon]) => (
                <button
                  key={id}
                  data-tour={`workflow-tab-${id}`}
                  onClick={() => navigate("/workflows", { tab: id === "catalog" ? null : id })}
                  className={cn(
                    "flex items-center gap-1.5 rounded-md px-2.5 py-1",
                    tab === id ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <Icon className="size-3.5" /> {label}
                  {id === "agents" && agents.data?.running && <Loader2 className="size-3 animate-spin text-sky-600" />}
                </button>
              ))}
            </div>
          }
        />

        {tab !== "agents" && agents.data && <AgentStrip status={agents.data} reload={agents.reload} />}

        {tab === "agents" ? (
          <WorkflowAgentsPanel status={agents.data} error={agents.error?.message ?? null} reload={agents.reload} />
        ) : tab === "day" ? (
          <WorkflowDayPanel catalogRevision={agents.data?.catalogRevision ?? 0} />
        ) : (
          <CatalogPanel agents={agents.data} />
        )}
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ the catalog */

function CatalogPanel({ agents }: { agents: AgentsStatus | null }) {
  const { query } = useRoute()
  const [q, setQ] = useState("")
  const dq = useDebounced(q, 200)
  const archived = query.get("archived") === "1"
  const list = useAsync(() => api.workflows({ q: dq || undefined, archived }), [dq, archived, agents?.catalogRevision])
  const wfs = list.data?.workflows ?? []
  const selected = wfs.find((w) => w.id === query.get("wf")) ?? wfs[0]

  if (list.error && !list.data) {
    return (
      <div className="rounded-xl border border-dashed bg-card">
        <EmptyState icon={WorkflowIcon} title="Workflows are not available">
          {list.error.message}
        </EmptyState>
      </div>
    )
  }
  const empty = list.data && list.data.workflows.length === 0 && !dq && !archived
  return (
    <div className="space-y-3">
      {list.data && (
        <p data-tour="workflow-summary" className="text-[12.5px] text-muted-foreground">
          <b className="font-semibold text-foreground">
            {wfs.length} {archived ? "archived" : ""} workflow{wfs.length === 1 ? "" : "s"}
          </b>
          {list.data.checkedThrough ? <> · your memory checked through {fmtWhenDay(list.data.checkedThrough)}</> : <> · not mapped yet</>}
          {list.data.archivedCount > 0 && (
            <>
              {" · "}
              <button className="underline-offset-2 hover:underline" onClick={() => navigate("/workflows", { archived: archived ? null : "1" })}>
                {archived ? "show current" : `${list.data.archivedCount} archived`}
              </button>
            </>
          )}
        </p>
      )}
      {empty ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState icon={WorkflowIcon} title={agents?.running ? "The workflow agents are mapping your work…" : "No workflows yet"}>
            {agents?.running ? (
              <>Drafts appear under Workflow agents as they are written; a workflow shows here once Review has checked every quote.</>
            ) : (
              <>
                Memory Layer's workflow agents read your memory through the same gate as any agent, draft the jobs you repeat, and
                publish only what memoryd can verify. Start them from <b>Workflow agents</b>.
              </>
            )}
          </EmptyState>
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-[300px_1fr]">
          <div className="space-y-2 self-start">
            <div className="relative">
              <Search className="absolute top-2 left-2.5 size-3.5 text-muted-foreground" />
              <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a workflow" className="h-8 pl-8 text-[12.5px]" />
            </div>
            <ul data-tour="workflow-list" className="space-y-2">
              {wfs.map((w) => (
                <li key={w.id}>
                  <WorkflowCard w={w} active={w.id === selected?.id} onClick={() => navigate("/workflows", { wf: w.id, archived: archived ? "1" : null })} />
                </li>
              ))}
            </ul>
          </div>
          {selected ? (
            <WorkflowDetailPanel key={selected.id} id={selected.id} revision={selected.revision} onChanged={list.reload} />
          ) : (
            <div className="rounded-xl border border-dashed bg-card">
              <EmptyState icon={Search} title="Nothing matches" />
            </div>
          )}
        </div>
      )}
    </div>
  )
}

const GRADE: Record<QualityGrade, { tone: Tone; label: string }> = {
  strong: { tone: "ok", label: "Strong evidence" },
  good: { tone: "outline", label: "Good evidence" },
  limited: { tone: "warn", label: "Limited evidence" },
}

const REVIEW: Record<ReviewStatus, { tone: Tone; label: string }> = {
  unreviewed: { tone: "muted", label: "Not reviewed" },
  needs_edits: { tone: "warn", label: "Needs edits" },
  reviewed: { tone: "ok", label: "Reviewed by you" },
}

function minutes(n: number | null | undefined) {
  if (n == null) return null
  return n < 1 ? "under a minute" : `about ${Math.round(n)} min`
}

function WorkflowCard({ w, active, onClick }: { w: WorkflowSummary; active: boolean; onClick: () => void }) {
  return (
    <button
      onClick={onClick}
      className={cn(
        "w-full rounded-xl border bg-card p-3 text-left shadow-xs transition-colors hover:bg-accent/50",
        active && "border-sky-500/60 ring-1 ring-sky-500/40",
      )}
    >
      <div className="text-[13.5px] leading-snug font-semibold">{w.title}</div>
      <div className="mt-1 text-[12px] text-muted-foreground">
        {w.frequency}
        {w.averageMinutes != null && <> · {minutes(w.averageMinutes)}</>} · {w.stageCount} steps
      </div>
      <div className="mt-2 flex flex-wrap gap-1">
        <Pill tone={GRADE[w.quality.grade].tone} dot>
          {GRADE[w.quality.grade].label}
        </Pill>
        {w.reviewStatus === "unreviewed" ? (
          <Pill tone="outline" className="border-sky-500/40 text-sky-700 dark:text-sky-300">
            New
          </Pill>
        ) : (
          <Pill tone={REVIEW[w.reviewStatus].tone}>{REVIEW[w.reviewStatus].label}</Pill>
        )}
        {w.openQuestions > 0 && <Pill>{w.openQuestions} open question{w.openQuestions === 1 ? "" : "s"}</Pill>}
        {w.userEdited && <Pill>Edited by you</Pill>}
      </div>
    </button>
  )
}

/* ------------------------------------------------------------------ one workflow */

function WorkflowDetailPanel({ id, revision, onChanged }: { id: string; revision: number; onChanged: () => void }) {
  const d = useAsync(() => api.workflow(id), [id, revision])
  if (!d.data) {
    return (
      <div className="rounded-xl border bg-card p-6 text-[12.5px] text-muted-foreground">
        {d.error ? d.error.message : <Loader2 className="size-4 animate-spin" />}
      </div>
    )
  }
  const changed = () => {
    d.reload()
    onChanged()
  }
  const w = d.data.workflow
  return (
    <div className="min-w-0 space-y-4">
      <Header w={w} onChanged={changed} />
      <Steps w={w} />
      {w.timing && <TimingCard w={w} />}
      <Insights w={w} />
      <Questions w={w} onChanged={changed} />
      <Reuse d={d.data} onChanged={d.reload} />
      <VersionHistory d={d.data} onChanged={changed} />
      <div data-tour="workflow-agent" className="flex gap-3 rounded-xl border border-sky-500/30 bg-sky-500/5 p-4">
        <ShieldCheck className="mt-0.5 size-5 shrink-0 text-sky-600 dark:text-sky-400" />
        <div className="space-y-1 text-[12.5px]">
          <p className="font-semibold">What an agent can get</p>
          <p className="text-muted-foreground">
            An agent with the <b className="text-foreground">workflow mapping</b> purpose calls <Code>find_workflows</Code> and{" "}
            <Code>get_workflow</Code>. It gets this workflow only through its own access: in full if every moment it cites is inside that
            access, only the steps it could have read itself otherwise (without the title, written from moments it may not see), or
            nothing. Archived workflows are never released. Every answer is masked and receipted.
          </p>
        </div>
      </div>
    </div>
  )
}

function Code({ children }: { children: ReactNode }) {
  return <code className="font-mono text-[11.5px] text-foreground">{children}</code>
}

function Header({ w, onChanged }: { w: CatalogWorkflow; onChanged: () => void }) {
  const act = useAction()
  const [edit, setEdit] = useState(false)
  const [f, setF] = useState({ title: w.title, description: w.description, trigger: w.trigger, outcome: w.outcome })
  const save = async (body: Parameters<typeof api.editWorkflow>[1]) => {
    const r = await act(() => api.editWorkflow(w.id, body))
    if (r) onChanged()
    return r
  }
  const exportMd = async () => {
    const r = await act(() => api.workflowMarkdown(w.id))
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
    <div data-tour="workflow-header" className="rounded-xl border bg-card p-4 shadow-xs">
      {edit ? (
        <div className="space-y-2">
          <Input value={f.title} onChange={(e) => setF({ ...f, title: e.target.value })} className="h-8 text-[14px] font-semibold" />
          <Textarea value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} rows={2} className="text-[12.5px]" />
          <div className="grid gap-2 sm:grid-cols-2">
            <label className="space-y-1 text-[11px] text-muted-foreground">
              Starts when
              <Input value={f.trigger} onChange={(e) => setF({ ...f, trigger: e.target.value })} className="h-8 text-[12.5px] text-foreground" />
            </label>
            <label className="space-y-1 text-[11px] text-muted-foreground">
              Ends with
              <Input value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })} className="h-8 text-[12.5px] text-foreground" />
            </label>
          </div>
          <div className="flex gap-2">
            <Button size="sm" onClick={async () => (await save({ expected_revision: w.revision, ...f })) && setEdit(false)}>
              <Check /> Save
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setEdit(false)}>
              Cancel
            </Button>
            <span className="self-center text-[11.5px] text-muted-foreground">The agents never overwrite what you edit.</span>
          </div>
        </div>
      ) : (
        <>
          <div className="flex items-start gap-2">
            <div className="min-w-0 flex-1">
              <h2 className="text-[16px] leading-snug font-semibold">
                {w.title}
                {edited.title && <span className="ml-2 align-middle text-[10.5px] font-normal text-muted-foreground">edited by you</span>}
              </h2>
              <p className="mt-1 text-[12.5px] text-muted-foreground">{w.description}</p>
            </div>
            <Button size="icon-xs" variant="ghost" title="Edit" onClick={() => setEdit(true)}>
              <Pencil />
            </Button>
          </div>
          <div className="mt-3 grid gap-2 text-[12.5px] sm:grid-cols-[1fr_auto_1fr] sm:items-center">
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-[10.5px] font-medium tracking-wide text-muted-foreground uppercase">Starts when</div>
              {w.trigger}
            </div>
            <ArrowRight className="mx-auto hidden size-4 text-muted-foreground sm:block" />
            <div className="rounded-lg border bg-background/60 px-3 py-2">
              <div className="text-[10.5px] font-medium tracking-wide text-muted-foreground uppercase">Ends with</div>
              {w.outcome}
            </div>
          </div>
        </>
      )}
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12px] text-muted-foreground">
        <span className="flex items-center gap-1">
          <Repeat className="size-3.5" /> {w.frequency}
        </span>
        {w.timing && (
          <span className="flex items-center gap-1">
            <Clock className="size-3.5" /> {minutes(w.timing.averageMinutes)} per run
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
        <div data-tour="workflow-review" className="flex rounded-lg border bg-background p-0.5 text-[12px]">
          {(Object.keys(REVIEW) as ReviewStatus[]).map((s) => (
            <button
              key={s}
              onClick={() => s !== w.reviewStatus && save({ expected_revision: w.revision, review_status: s })}
              className={cn(
                "rounded-md px-2 py-0.5",
                w.reviewStatus === s ? "bg-accent font-medium text-foreground" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {REVIEW[s].label}
            </button>
          ))}
        </div>
        <span className="flex-1" />
        <Button size="xs" variant="outline" onClick={exportMd}>
          <Download /> Markdown
        </Button>
        <Button size="xs" variant="outline" onClick={() => save({ expected_revision: w.revision, archived: !w.archived })}>
          {w.archived ? <ArchiveRestore /> : <Archive />} {w.archived ? "Restore" : "Archive"}
        </Button>
      </div>
      <p className="mt-2 text-[11px] text-muted-foreground">
        Mapped by the workflow agents · last checked {fmtWhen(w.lastReviewedAt)} · revision {w.revision}
        {w.lastChangedBy === "owner" && " · last changed by you"}
      </p>
    </div>
  )
}

const KIND: Record<ProcedureKind, string> = {
  action: "Do",
  input: "Input",
  output: "Output",
  decision: "Decide",
  check: "Check",
}

function Steps({ w }: { w: CatalogWorkflow }) {
  return (
    <div className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-[11px]">{w.evidenceStatus === "supported-steps" ? "every step quotes your memory" : "some steps need confirming"}</span>}>
        Steps
      </SectionLabel>
      <ol data-tour="workflow-steps" className="mt-3 space-y-0">
        {w.stages.map((s, i) => (
          <StageRow key={i} s={s} n={i + 1} last={i === w.stages.length - 1} />
        ))}
      </ol>
      <p className="mt-3 flex items-start gap-1.5 text-[11px] text-muted-foreground">
        <Quote className="mt-px size-3 shrink-0" />
        Text match, not execution verification: memoryd checked that each quote appears word for word in a moment it could read, at that
        second, in that app. It shows where the text was seen, not that the step worked.
      </p>
    </div>
  )
}

function StageRow({ s, n, last }: { s: Stage; n: number; last: boolean }) {
  const [open, setOpen] = useState(n === 1)
  return (
    <li className="relative grid grid-cols-[28px_1fr] gap-3 pb-4 last:pb-0">
      {!last && <span aria-hidden className="absolute top-7 bottom-0 left-[13px] w-px bg-border" />}
      <span className="z-10 flex size-7 items-center justify-center rounded-full border bg-background text-[12px] font-semibold tabular">{n}</span>
      <div className="min-w-0 pt-0.5">
        <button onClick={() => setOpen((o) => !o)} className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 text-left">
          {open ? <ChevronDown className="size-3.5 text-muted-foreground" /> : <ChevronRight className="size-3.5 text-muted-foreground" />}
          <span className="text-[13px] font-medium">{s.name}</span>
          {s.apps.map((a) => (
            <Pill key={a}>{a}</Pill>
          ))}
          <span className="text-[11px] text-muted-foreground tabular">
            seen on {s.observedDays} day{s.observedDays === 1 ? "" : "s"}
          </span>
        </button>
        <p className="mt-0.5 pl-5 text-[12.5px] text-muted-foreground">{s.description}</p>
        {open && (
          <ul className="mt-2 space-y-2 pl-5">
            {s.procedure.map((p, i) => (
              <li key={i} className="text-[12.5px]">
                <div className="flex items-baseline gap-2">
                  <span className="w-[46px] shrink-0 text-[10.5px] font-semibold tracking-wide text-sky-700 uppercase dark:text-sky-300">
                    {KIND[p.kind]}
                  </span>
                  <span>{p.text}</span>
                </div>
                <blockquote className="mt-1 ml-[54px] rounded-md border-l-2 border-sky-500/40 bg-muted/50 px-2 py-1 text-[11.5px] leading-snug">
                  “{p.quote}”
                  <span className="ml-1.5 font-mono text-[10.5px] text-muted-foreground">
                    {p.app} · {fmtWhen(p.timestamp)}
                  </span>
                </blockquote>
              </li>
            ))}
            {s.openQuestions.map((q) => (
              <li key={q} className="flex items-start gap-1.5 text-[12px] text-warn-fg">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0" /> {q}
              </li>
            ))}
          </ul>
        )}
      </div>
    </li>
  )
}

function TimingCard({ w }: { w: CatalogWorkflow }) {
  const t = w.timing!
  return (
    <div data-tour="workflow-timing" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-[11px]">estimated elapsed time, including pauses</span>}>Time per run</SectionLabel>
      <p className="mt-2 text-[13px]">
        <b className="font-semibold">{minutes(t.averageMinutes)}</b>
        <span className="text-muted-foreground">
          {" "}
          on average across {t.sampleCount} timed run{t.sampleCount === 1 ? "" : "s"}
          {t.sampleCount > 1 && ` (${t.minMinutes}–${t.maxMinutes} min)`}. memoryd computed this from the verified start and end of each run;
          no model estimated it.
        </span>
      </p>
      <ul className="mt-2 divide-y">
        {t.runs.map((r) => (
          <li key={r.start.ref} className="grid grid-cols-[150px_1fr] gap-3 py-1.5 text-[12px]">
            <span className="tabular">
              {fmtWhen(r.start.timestamp)} → {fmtTime(r.end.timestamp)}
            </span>
            <span className="min-w-0 text-muted-foreground">{r.summary}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Insights({ w }: { w: CatalogWorkflow }) {
  const lists: [string, string[]][] = [
    ["Variations", w.variations],
    ["Handoffs", w.handoffs],
    ["Limitations", w.limitations],
  ]
  if (!w.bottlenecks.length && lists.every(([, l]) => !l.length)) return null
  return (
    <div data-tour="workflow-variations" className="grid gap-4 rounded-xl border bg-card p-4 shadow-xs sm:grid-cols-2">
      {w.bottlenecks.length > 0 && (
        <div className="sm:col-span-2">
          <SectionLabel>Where it slows down</SectionLabel>
          <ul className="mt-2 space-y-1.5">
            {w.bottlenecks.map((b) => (
              <li key={b.label} className="rounded-lg border border-warn-bd bg-warn-bg/40 px-3 py-2 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-2">
                  <b className="font-medium">{b.label}</b>
                  <Pill tone="warn">{b.type}</Pill>
                  <span className="text-[11px] text-muted-foreground">in “{b.stage}” · {b.control === "direct" ? "yours to change" : b.control}</span>
                </div>
                <p className="mt-0.5 text-muted-foreground">{b.detail}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
      {lists.map(([title, items]) =>
        items.length ? (
          <div key={title}>
            <SectionLabel>{title}</SectionLabel>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-[12.5px] text-muted-foreground marker:text-border">
              {items.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </div>
        ) : null,
      )}
    </div>
  )
}

const ANSWERS_HEADER = "Workflow answers (user supplied):"

function Questions({ w, onChanged }: { w: CatalogWorkflow; onChanged: () => void }) {
  const act = useAction()
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [note, setNote] = useState("")
  const [base, answered] = (w.userCorrection ?? "").split(ANSWERS_HEADER)
  const questions = w.openQuestions
  const filled = Object.entries(answers).filter(([, a]) => a.trim())
  const submit = async () => {
    const r = await act(
      () => api.correctWorkflow(w.id, note.trim() || null, filled.map(([question, answer]) => ({ question, answer }))),
      "Saved. The workflow agents will use it next time they check this workflow.",
    )
    if (r) {
      setAnswers({})
      setNote("")
      onChanged()
    }
  }
  return (
    <div data-tour="workflow-questions" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>Tell the agents</SectionLabel>
      {questions.length > 0 && (
        <ul className="mt-2 space-y-2">
          {questions.map((q) => (
            <li key={q} className="space-y-1">
              <p className="flex items-start gap-1.5 text-[12.5px]">
                <MessageSquareText className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" /> {q}
              </p>
              <Input
                value={answers[q] ?? ""}
                onChange={(e) => setAnswers({ ...answers, [q]: e.target.value })}
                placeholder="Your answer"
                className="ml-5 h-8 w-[calc(100%-1.25rem)] text-[12.5px]"
              />
            </li>
          ))}
        </ul>
      )}
      <Textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={2}
        placeholder="Anything the map gets wrong or leaves out, in your words."
        className="mt-2 text-[12.5px]"
      />
      <div className="mt-2 flex items-center gap-2">
        <Button size="sm" disabled={!note.trim() && !filled.length} onClick={submit}>
          Save for the agents
        </Button>
        <span className="text-[11.5px] text-muted-foreground">Kept with this workflow; the agents must respect it and never overwrite it.</span>
      </div>
      {(base?.trim() || answered?.trim()) && (
        <div className="mt-3 rounded-lg border bg-background/60 px-3 py-2 text-[12px] whitespace-pre-wrap">
          <div className="mb-1 text-[10.5px] font-medium tracking-wide text-muted-foreground uppercase">What you told them</div>
          {base?.trim()}
          {answered?.trim() && (
            <>
              {base?.trim() && "\n\n"}
              {answered.trim()}
            </>
          )}
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ reuse: skill and guide */

function Reuse({ d, onChanged }: { d: WorkflowDetail; onChanged: () => void }) {
  const act = useAction()
  const { status } = useAppData()
  const [busy, setBusy] = useState<"skill" | "sop" | "install" | null>(null)
  const w = d.workflow
  const run = async (kind: "skill" | "sop") => {
    setBusy(kind)
    await act(() => api.draftWorkflow(w.id, kind), kind === "skill" ? "Skill drafted" : "Guide drafted")
    setBusy(null)
    onChanged()
  }
  const install = async () => {
    setBusy("install")
    const r = await act(() => api.installSkill(w.id))
    setBusy(null)
    if (r?.installed) toast.success(`Installed for ${r.installed.paths.length} agent${r.installed.paths.length === 1 ? "" : "s"}`)
    onChanged()
  }
  const stale = (rev?: number) => rev != null && rev !== w.revision
  return (
    <div data-tour="workflow-reuse" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>Reuse it</SectionLabel>
      <p className="mt-1 text-[12px] text-muted-foreground">
        Claude drafts these from this map alone (its steps and quotes, already masked), only when you press the button. Nothing is installed
        unless you install it.
      </p>
      <div className="mt-3 grid gap-3 lg:grid-cols-2">
        <div className="rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <Sparkles className="size-4 text-sky-600" />
            <span className="text-[13px] font-medium">Agent skill</span>
            <span className="flex-1" />
            <Button size="xs" variant="outline" disabled={busy !== null} onClick={() => run("skill")}>
              {busy === "skill" ? <Loader2 className="animate-spin" /> : <Play />} {d.skill ? "Redraft" : "Draft"}
            </Button>
          </div>
          {d.skill ? (
            <SkillView s={d.skill} stale={stale(d.skill.workflowRevision)} busy={busy === "install"} onInstall={install} demo={!!status?.demo} />
          ) : (
            <p className="mt-2 text-[12px] text-muted-foreground">A SKILL.md your agents load when this job comes up, with a link back to the verified map.</p>
          )}
        </div>
        <div className="rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <FileText className="size-4 text-sky-600" />
            <span className="text-[13px] font-medium">Step-by-step guide</span>
            <span className="flex-1" />
            <Button size="xs" variant="outline" disabled={busy !== null} onClick={() => run("sop")}>
              {busy === "sop" ? <Loader2 className="animate-spin" /> : <Play />} {d.guide ? "Redraft" : "Draft"}
            </Button>
          </div>
          {d.guide ? (
            <GuideView g={d.guide} stale={stale(d.guide.workflowRevision)} />
          ) : (
            <p className="mt-2 text-[12px] text-muted-foreground">A procedure a new teammate could follow, with what to expect after each step.</p>
          )}
        </div>
      </div>
    </div>
  )
}

function SkillView({ s, stale, busy, onInstall, demo }: { s: SkillDraft; stale: boolean; busy: boolean; onInstall: () => void; demo: boolean }) {
  const [open, setOpen] = useState(false)
  const body = `---\nname: ${s.name}\ndescription: ${JSON.stringify(s.description)}\n---\n\n${s.instructions}\n`
  return (
    <div className="mt-2 space-y-2 text-[12px]">
      <div>
        <span className="font-mono text-[11.5px] font-medium">{s.name}</span>
        <p className="text-muted-foreground">{s.description}</p>
      </div>
      {stale && <p className="text-warn-fg">The workflow changed since this draft. Redraft it to include the changes.</p>}
      <div className="flex flex-wrap gap-1.5">
        <Button size="xs" variant="ghost" onClick={() => setOpen((o) => !o)}>
          {open ? <ChevronDown /> : <ChevronRight />} SKILL.md
        </Button>
        <CopyButton text={body} />
        <Button size="xs" disabled={busy} onClick={onInstall}>
          {busy ? <Loader2 className="animate-spin" /> : <Download />} Install
        </Button>
      </div>
      {open && <pre className="max-h-72 overflow-auto rounded-md bg-muted/60 p-2 font-mono text-[11px] whitespace-pre-wrap">{body}</pre>}
      {s.installed && (
        <p className="text-[11px] text-muted-foreground">
          Installed {fmtAgo(s.installed.at)}
          {demo ? " in the sandbox's agent folder" : ""}: {s.installed.paths.map((p) => p.split("/").slice(-4).join("/")).join(", ")}
        </p>
      )}
      <p className="text-[11px] text-muted-foreground">Drafted by {s.by === "recorded" ? "Claude (recorded for the demo)" : `Claude ${s.by}`}. Not execution-tested.</p>
    </div>
  )
}

function GuideView({ g, stale }: { g: GuideDraft; stale: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-2 space-y-2 text-[12px]">
      <div>
        <span className="font-medium">{g.title}</span>
        <p className="text-muted-foreground">{g.summary}</p>
      </div>
      {stale && <p className="text-warn-fg">The workflow changed since this draft. Redraft it to include the changes.</p>}
      <Button size="xs" variant="ghost" onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown /> : <ChevronRight />} {g.steps.length} steps
      </Button>
      {open && (
        <div className="space-y-2">
          {g.prerequisites.length > 0 && <p className="text-muted-foreground">Before you start: {g.prerequisites.join("; ")}</p>}
          <ol className="list-decimal space-y-1.5 pl-5">
            {g.steps.map((st) => (
              <li key={st.title}>
                <b className="font-medium">{st.title}.</b> {st.instruction}
                <div className="text-muted-foreground">You should see: {st.expectedResult}</div>
              </li>
            ))}
          </ol>
          {g.exceptions.length > 0 && <p className="text-muted-foreground">Exceptions: {g.exceptions.join(" · ")}</p>}
          {g.questions.length > 0 && <p className="text-warn-fg">Ask the owner: {g.questions.join(" · ")}</p>}
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ history */

function VersionHistory({ d, onChanged }: { d: WorkflowDetail; onChanged: () => void }) {
  const act = useAction()
  const now = useNow(60_000)
  const [open, setOpen] = useState(false)
  if (!d.versions.length) return null
  const restore = async (rev: number) => {
    const r = await act(() => api.editWorkflow(d.workflow.id, { expected_revision: d.workflow.revision, restore_revision: rev }), `Restored revision ${rev}`)
    if (r) onChanged()
  }
  return (
    <div className="rounded-xl border bg-card p-4 shadow-xs">
      <button onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-2 text-left">
        <History className="size-3.5 text-muted-foreground" />
        <SectionLabel>Earlier versions</SectionLabel>
        <span className="text-[11px] text-muted-foreground">{d.versions.length}</span>
        <span className="flex-1" />
        {open ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
      </button>
      {open && (
        <ul className="mt-2 divide-y">
          {[...d.versions].reverse().map((v) => (
            <li key={`${v.revision}-${v.savedAt}`} className="flex items-center gap-3 py-1.5 text-[12px]">
              <span className="tabular">Revision {v.revision}</span>
              <span className="text-muted-foreground">
                replaced {fmtAgo(v.savedAt, now)} by {v.by === "owner" ? "your edit" : "the agents"}
              </span>
              <span className="flex-1" />
              <Button size="xs" variant="ghost" onClick={() => restore(v.revision)}>
                Restore
              </Button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ shared bits for the other panels */

export function RunButton({ status, reload, size = "sm" }: { status: AgentsStatus; reload: () => void; size?: "sm" | "xs" }) {
  const act = useAction()
  const [busy, setBusy] = useState(false)
  const go = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    await act(fn)
    setBusy(false)
    reload()
  }
  if (status.running) {
    return (
      <Button size={size} variant="outline" disabled={busy} onClick={() => go(api.stopWorkflowAgents)}>
        <Square /> Stop
      </Button>
    )
  }
  const resume = status.run?.state === "incomplete" || status.cycle?.status === "paused"
  return (
    <Button data-tour="workflow-run" size={size} disabled={busy} onClick={() => go(api.runWorkflowAgents)}>
      {busy ? <Loader2 className="animate-spin" /> : <Play />} {resume ? "Resume update" : "Update now"}
    </Button>
  )
}
