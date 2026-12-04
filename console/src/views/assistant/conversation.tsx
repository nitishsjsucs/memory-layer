// One conversation: its turns (question, answer, what the answer read, its cost, a proposal), and the composer.
//
// The answer appears as memoryd writes it: each `assistant` event (the conversation's id only) refetches the
// conversation, which carries the answer so far. Screen readers hear "answering" once and the answer once it ends,
// never each new piece.
import { useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowUp, ChevronDown, ChevronRight, Info, ListChecks, Loader2, MessageSquareText, Sparkles, Square } from "lucide-react"
import {
  api,
  assistantApi,
  toApiError,
  type AssistantChat,
  type AssistantPage,
  type AssistantProposal,
  type AssistantStatus,
  type AssistantTurn,
  type TurnCost,
} from "@/lib/api"
import { errorText, runAction, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtNumber, fmtTime } from "@/lib/format"
import { href, useAsync } from "@/lib/hooks"
import { useLiveState } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { DecisionBadge, EmptyState, Pill } from "@/components/bits"
import { ErrorBlock, LoadingBlock, LoadingRows } from "@/components/states"
import { AnswerText } from "./answer"
import type { OpenPage } from "./page"
import { panel } from "./store"

const QUESTION_MAX = 4000

export function Conversation({
  status,
  chatId,
  open,
  focus,
  onChanged,
}: {
  status: AssistantStatus
  chatId: string | null
  open: OpenPage
  focus: number
  onChanged: () => void
}) {
  const { online } = useConnection()
  const live = useLiveState()
  const runningHere = !!chatId && status.running?.chat_id === chatId
  const chat = useAsync(() => assistantApi.assistantChat(chatId!), [chatId], {
    enabled: online && !!chatId,
    refreshOn: ["assistant", "forget", "catalog"],
    // Without the event stream, poll while an answer is being written.
    intervalMs: runningHere && live !== "live" ? 1000 : undefined,
  })
  const data = chat.data && chat.data.id === chatId ? chat.data : null
  const [announce, setAnnounce] = useAnnouncer(data)
  const [text, setText] = useState("")
  const [sending, setSending] = useState(false)
  const [sendError, setSendError] = useState<string | null>(null)

  const scroller = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  useEffect(() => {
    const el = scroller.current
    if (el && pinned.current) el.scrollTop = el.scrollHeight
  }, [data])

  const feedbackHere = data?.mode === "feedback" && !!open.workflowId && data.workflow_id === open.workflowId
  const page: AssistantPage = open.page

  async function ask(body: { question?: string; feedback_workflow_id?: string }) {
    setSending(true)
    setSendError(null)
    try {
      const r = await assistantApi.askAssistant({ ...body, page, chat_id: body.feedback_workflow_id ? undefined : (chatId ?? undefined) })
      if (body.question) setText("")
      setAnnounce("Asked. Your assistant is answering.")
      pinned.current = true
      if (r.chat_id !== chatId) panel.show(r.chat_id)
      onChanged()
    } catch (e) {
      setSendError(errorText(toApiError(e))) // the question stays in the box: nothing was sent
    } finally {
      setSending(false)
    }
  }

  const stop = () => void runAction(() => assistantApi.stopAssistant()).then(onChanged)

  if (chatId && chat.error?.kind === "not_found") {
    return (
      <EmptyState
        icon={Info}
        title="This conversation was deleted"
        className="h-full"
        action={
          <Button size="sm" variant="outline" onClick={() => panel.show(null)}>
            Start a new one
          </Button>
        }
      />
    )
  }

  const blocked = status.can_ask ? null : status.running ? null : status.why_not
  const elsewhere = status.running && status.running.chat_id !== chatId ? status.running : null
  const canSend = online && !sending && status.can_ask && text.trim().length > 0
  return (
    <div className="flex h-full min-h-0 flex-col">
      {open.workflowId && !feedbackHere && (
        <div className="border-b px-3 py-2">
          <Button
            size="xs"
            variant="outline"
            className="w-full justify-start"
            disabled={!online || sending || !status.can_ask}
            onClick={() => void ask({ feedback_workflow_id: open.workflowId! })}
          >
            <MessageSquareText /> Give feedback on this workflow
          </Button>
        </div>
      )}
      {data?.mode === "feedback" && data.workflow_id && <FeedbackHeader workflowId={data.workflow_id} />}

      <div
        ref={scroller}
        className="min-h-0 flex-1 overflow-y-auto px-3 py-3"
        onScroll={(e) => {
          const el = e.currentTarget
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 48
        }}
      >
        {!chatId ? (
          <Intro onPick={setText} />
        ) : !data ? (
          chat.error ? (
            <ErrorBlock title="This conversation could not be loaded" error={chat.error} onRetry={chat.reload} />
          ) : (
            <LoadingRows rows={3} label="Loading the conversation" />
          )
        ) : (
          <ol aria-label="Conversation" className="space-y-5">
            {data.turns.map((t) => (
              <Turn key={t.id} turn={t} chat={data} />
            ))}
          </ol>
        )}
      </div>

      <p aria-live="polite" className="sr-only">
        {announce}
      </p>

      <form
        className="space-y-1.5 border-t px-3 pt-2 pb-3"
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          if (canSend) void ask({ question: text.trim() })
        }}
      >
        {elsewhere ? (
          <p role="status" className="text-xs text-muted-foreground">
            Your assistant is answering in{" "}
            <button type="button" className="font-medium underline underline-offset-2" onClick={() => panel.show(elsewhere.chat_id)}>
              another conversation
            </button>
            .
          </p>
        ) : (
          blocked && (
            <p role="status" className="text-xs text-warn-fg">
              {blocked}
            </p>
          )
        )}
        {sendError && (
          <p role="alert" className="text-xs text-bad-fg">
            {sendError}
          </p>
        )}
        <p id="assistant-composer-hint" className="sr-only">
          Enter asks; Shift+Enter starts a new line.
        </p>
        <Composer
          value={text}
          onChange={setText}
          focus={focus}
          placeholder={data?.mode === "feedback" ? "Answer the questions, or add feedback…" : "Ask about your memory or workflows…"}
          onSubmit={() => canSend && void ask({ question: text.trim() })}
        />
        <div className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground" title="Memory Layer builds this from your memory, masked">
            {data?.mode === "feedback" ? "Sends the workflow this feedback is about" : `Sends ${open.label}`}
          </span>
          {runningHere || elsewhere ? (
            <Button type="button" size="sm" variant="outline" onClick={stop} disabled={!online || status.running?.stopping}>
              <Square className="size-3" /> {status.running?.stopping ? "Stopping…" : "Stop"}
            </Button>
          ) : (
            <Button type="submit" size="sm" disabled={!canSend} aria-label="Ask">
              {sending ? <Loader2 className="animate-spin" /> : <ArrowUp />} Ask
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}

/** "Answering" once when a turn starts, the answer once it ends: never per piece. */
function useAnnouncer(chat: AssistantChat | null): [string, (s: string) => void] {
  const [text, setText] = useState("")
  const running = useRef(new Set<string>())
  useEffect(() => {
    if (!chat) return
    for (const t of chat.turns) {
      if (t.state === "running") {
        running.current.add(t.id)
      } else if (running.current.delete(t.id)) {
        const answer = (t.answer ?? "").replace(/\s+/g, " ").trim()
        const said =
          t.state === "finished"
            ? `Your assistant answered: ${answer.length > 600 ? `${answer.slice(0, 600)}…` : answer}`
            : t.state === "stopped"
              ? "Stopped."
              : t.state === "removed"
                ? "The answer was removed."
                : `The answer did not finish: ${t.error ?? t.state}.`
        setText(t.proposal?.state === "proposed" ? `${said} It proposes a change to the workflow.` : said)
      }
    }
  }, [chat])
  return [text, setText]
}

function Composer({
  value,
  onChange,
  onSubmit,
  focus,
  placeholder,
}: {
  value: string
  onChange: (v: string) => void
  onSubmit: () => void
  focus: number
  placeholder: string
}) {
  const ref = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    if (focus > 0) ref.current?.focus()
  }, [focus])
  return (
    <Textarea
      ref={ref}
      value={value}
      maxLength={QUESTION_MAX}
      rows={2}
      aria-label="Ask your assistant"
      aria-describedby="assistant-composer-hint"
      placeholder={placeholder}
      className="max-h-40 min-h-14 resize-none text-[13px]"
      onChange={(e) => onChange(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
          e.preventDefault()
          onSubmit()
        }
      }}
    />
  )
}

function Intro({ onPick }: { onPick: (q: string) => void }) {
  const ideas = ["What did I work on yesterday?", "Which of my workflows have I not reviewed yet?", "What was I doing around 10 this morning?"]
  return (
    <EmptyState icon={Sparkles} title="Ask about your memory and workflows">
      <p>It reads your memory within its access, masked, and every read writes a receipt you can open from the answer.</p>
      <p className="mt-1">Enter asks; Shift+Enter starts a new line.</p>
      <ul className="mt-3 space-y-1.5" aria-label="Ideas">
        {ideas.map((q) => (
          <li key={q}>
            <button
              type="button"
              className="w-full rounded-md border bg-card px-2.5 py-1.5 text-left text-xs text-foreground hover:bg-accent"
              onClick={() => onPick(q)}
            >
              {q}
            </button>
          </li>
        ))}
      </ul>
    </EmptyState>
  )
}

function FeedbackHeader({ workflowId }: { workflowId: string }) {
  const { online } = useConnection()
  const wf = useAsync(() => api.workflow(workflowId), [workflowId], { enabled: online, refreshOn: ["catalog"] })
  return (
    <div className="border-b px-3 py-2 text-xs text-muted-foreground">
      Feedback on{" "}
      <a href={href("/workflows", { wf: workflowId })} className="font-medium text-foreground underline underline-offset-2">
        {wf.data?.workflow.title ?? (wf.error ? "a workflow no longer in the catalog" : "this workflow")}
      </a>
    </div>
  )
}

/* ---------------------------------------------------------------- one turn */

const ENDED: Partial<Record<AssistantTurn["state"], { text: string; tone: "muted" | "warn" | "bad" }>> = {
  stopped: { text: "Stopped", tone: "muted" },
  timed_out: { text: "Ran out of time", tone: "warn" },
  interrupted: { text: "Cut off when memoryd restarted", tone: "warn" },
  failed: { text: "Failed", tone: "bad" },
}

function Turn({ turn, chat }: { turn: AssistantTurn; chat: AssistantChat }) {
  if (turn.state === "removed") {
    return (
      <li className="flex gap-2 rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground">
        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
        <span>
          A question and its answer were removed here: {turn.removed?.why ?? "memory it used is gone"}.
        </span>
      </li>
    )
  }
  const running = turn.state === "running"
  const ended = ENDED[turn.state]
  return (
    <li className="space-y-2">
      {turn.question && (
        <div className="ml-6 rounded-lg bg-muted px-3 py-2 text-[13px] whitespace-pre-wrap break-words">
          <span className="sr-only">You asked: </span>
          {turn.question}
        </div>
      )}
      <div className="space-y-2" aria-busy={running || undefined}>
        <span className="sr-only">Your assistant: </span>
        {turn.answer ? (
          <AnswerText text={turn.answer} id={turn.id} />
        ) : (
          !running && turn.state === "finished" && <p className="text-xs text-muted-foreground">No answer was written.</p>
        )}
        {running && (
          <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin" aria-hidden />
            {turn.stopping ? "Stopping…" : (turn.doing ?? (turn.answer ? "Writing…" : "Thinking…"))}
          </p>
        )}
        {turn.sample && (
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone="muted">Sample answer</Pill>
            <span className="text-xs text-muted-foreground">Written by hand for the sandbox; its reads below are real.</span>
          </div>
        )}
        {ended && (
          <div className="flex flex-wrap items-center gap-2">
            <Pill tone={ended.tone}>{ended.text}</Pill>
            {turn.error && turn.state !== "stopped" && <span className="text-xs text-muted-foreground">{turn.error}</span>}
          </div>
        )}
        {turn.page_note && (
          <p className="text-xs text-muted-foreground">
            Part of the page you had open was not sent: it is outside your assistant's access or no longer in your memory.
          </p>
        )}
        {turn.proposal && <Proposal p={turn.proposal} />}
        {!running && <TurnFooter turn={turn} chatId={chat.id} />}
      </div>
    </li>
  )
}

function costText(c: TurnCost | null | undefined): string | null {
  if (!c) return null
  const parts: string[] = []
  if (c.usd != null) parts.push(`$${c.usd < 0.01 ? c.usd.toFixed(4) : c.usd.toFixed(2)}`)
  if (c.duration_ms) parts.push(`${(c.duration_ms / 1000).toFixed(1)} s`)
  const tokens = (c.input_tokens ?? 0) + (c.output_tokens ?? 0)
  if (tokens) parts.push(`${fmtNumber(tokens)} tokens`)
  return parts.length ? parts.join(" · ") : null
}

function TurnFooter({ turn, chatId }: { turn: AssistantTurn; chatId: string }) {
  const [open, setOpen] = useState(false)
  const read = turn.read
  const cost = costText(turn.cost)
  const id = `read-${turn.id}`
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <button
          type="button"
          className="inline-flex items-center gap-1 font-medium text-foreground/80 hover:text-foreground"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
        >
          {open ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}
          {read
            ? `Read ${read.moments} ${read.moments === 1 ? "moment" : "moments"} · ${read.receipts} ${read.receipts === 1 ? "receipt" : "receipts"}`
            : `What this turn read (${turn.receipts.length} ${turn.receipts.length === 1 ? "receipt" : "receipts"})`}
        </button>
        <span>{turn.sample ? "No model was used" : (cost ?? "Cost not reported")}</span>
        {turn.finished_at && <time dateTime={turn.finished_at}>{fmtTime(turn.finished_at)}</time>}
      </div>
      {open && <ReadList id={id} turnId={turn.id} chatId={chatId} />}
    </div>
  )
}

const TOOL_LABEL: Record<string, string> = {
  assistant_turn: "Sent to the model: your question, the conversation, the page",
  search_memory: "Searched your memory",
  get_context: "Read context",
  recent_activity: "Read recent activity",
  find_workflows: "Looked for workflows",
  get_workflow: "Read a workflow",
  reconstruct_day: "Read a day",
  activity_summary: "Read an activity summary",
  refine_workflow: "Proposed a change to the workflow",
}

/** "What this turn read": exactly the turn's receipts, each opening on the Receipts screen. */
function ReadList({ id, turnId, chatId }: { id: string; turnId: string; chatId: string }) {
  const { online } = useConnection()
  const rows = useAsync(() => assistantApi.assistantTurnReceipts(turnId), [turnId], { enabled: online, refreshOn: ["forget"] })
  if (!rows.data) {
    return (
      <div id={id}>
        {rows.error ? (
          <ErrorBlock title="Its receipts could not be loaded" error={rows.error} onRetry={rows.reload} className="py-4" />
        ) : (
          <LoadingBlock label="Loading its receipts…" className="py-3" />
        )}
      </div>
    )
  }
  return (
    <ul id={id} aria-label="What this turn read" className="space-y-1 rounded-md border bg-card p-2 text-xs" data-chat={chatId}>
      {rows.data.receipts.map((r) => {
        const masked = Object.values(r.masked ?? {}).reduce((a, b) => a + b, 0)
        return (
          <li key={r.seq} className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <a href={href("/receipts", { seq: String(r.seq) })} className="font-medium text-primary underline underline-offset-2">
              Receipt {r.seq}
            </a>
            <span className="min-w-0 flex-1 truncate">
              {r.tool === "assistant_turn" && r.sent_to_model === false ? "Not sent to a model: a sample turn" : (TOOL_LABEL[r.tool] ?? r.tool)}
            </span>
            <DecisionBadge decision={r.decision} />
            <span className="w-full text-muted-foreground">
              {r.released.length} {r.released.length === 1 ? "moment" : "moments"}
              {masked ? ` · ${masked} masked` : ""}
              {r.decision !== "allow" && r.reason ? ` · ${r.reason.replace(/_/g, " ")}` : ""}
            </span>
          </li>
        )
      })}
      {rows.data.receipts.length === 0 && <li className="text-muted-foreground">No receipts are left for this turn.</li>}
    </ul>
  )
}

/* ---------------------------------------------------------------- a proposal */

const FIELD_LABEL: Record<string, string> = { title: "Title", description: "Description", trigger: "Trigger", outcome: "Outcome" }

function Proposal({ p }: { p: AssistantProposal }) {
  const { online } = useConnection()
  const wf = useAsync(() => api.workflow(p.workflow_id), [p.workflow_id], { enabled: online, refreshOn: ["catalog"] })
  const w = wf.data?.workflow
  const [busy, setBusy] = useState(false)
  const changes = Object.entries(p.changes) as ["title" | "description" | "trigger" | "outcome", string][]
  const stale = !!w && changes.length > 0 && p.workflow_revision != null && w.revision !== p.workflow_revision
  const decide = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true)
    await runAction(fn, done)
    setBusy(false)
  }
  return (
    <section aria-label="Proposed change to the workflow" className="space-y-2 rounded-lg border bg-card p-3">
      <div className="flex items-center gap-2">
        <ListChecks className="size-3.5 text-muted-foreground" aria-hidden />
        <p className="min-w-0 flex-1 truncate text-xs font-medium">Proposed change{w ? ` to “${w.title}”` : ""}</p>
        {p.state !== "proposed" && <Pill tone={p.state === "applied" ? "ok" : "muted"}>{p.state === "applied" ? "Applied" : "Dismissed"}</Pill>}
      </div>
      <div>
        <p className="text-xs text-muted-foreground">Adds to the workflow's notes, which its agents read</p>
        <p className="mt-0.5 rounded border-l-2 pl-2 text-[13px]">User feedback: {p.learning}</p>
      </div>
      {changes.map(([k, v]) => (
        <div key={k}>
          <p className="text-xs text-muted-foreground">{FIELD_LABEL[k] ?? k}</p>
          {w && p.state === "proposed" && (
            <p className="text-xs text-muted-foreground line-through">
              <span className="sr-only">Now: </span>
              {w[k] || "(empty)"}
            </p>
          )}
          <p className="text-[13px]">
            <span className="sr-only">{p.state === "proposed" ? "After Apply: " : "Proposed: "}</span>
            {v}
          </p>
        </div>
      ))}
      {changes.length === 0 && <p className="text-xs text-muted-foreground">No change to its title, description, trigger or outcome.</p>}
      {p.state === "proposed" ? (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button
            size="xs"
            disabled={busy || !online || stale || !w}
            onClick={() => void decide(() => assistantApi.applyAssistantProposal(p.id), "Applied to the workflow")}
          >
            Apply
          </Button>
          <Button size="xs" variant="outline" disabled={busy || !online} onClick={() => void decide(() => assistantApi.dismissAssistantProposal(p.id), "Dismissed")}>
            Dismiss
          </Button>
          {stale && <span className="text-xs text-warn-fg">The workflow changed since this was proposed. Ask again.</span>}
          {wf.error && <span className="text-xs text-warn-fg">The workflow is no longer in the catalog.</span>}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          {p.state === "applied" ? "Applied" : "Dismissed: nothing changed"}
          {p.decided_at ? ` ${fmtAgo(p.decided_at)}` : ""}.{" "}
          <a href={href("/workflows", { wf: p.workflow_id })} className="font-medium underline underline-offset-2">
            Open the workflow
          </a>
        </p>
      )}
    </section>
  )
}
