/**
 * The guided demo: a step-by-step walk through every use case, on the live sandbox (memoryd dev).
 *
 * Each step can run a real action (an agent asking memoryd, approving consent, pausing, forgetting), move the console
 * to the right screen, and spotlight the part worth pointing at. Next runs the step's action once; Back revisits a
 * step without running it again. Only available when memoryd says it is the sandbox (status.demo).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react"
import { ArrowLeft, ArrowRight, ChevronDown, Loader2, Play, RotateCcw, X } from "lucide-react"
import { type AgentSession, type AgentWorkflow, type DemoAgentResult } from "@/lib/api"
import { useAppData } from "@/lib/app-data"
import { fmtTime, purposeLabel, reasonLabel } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { AgentAvatar } from "@/components/bits"
import { Masked } from "./masked"
import { STEPS, type StepResult, type RunCtx } from "./steps"

/* ------------------------------------------------------------------ store */

type TourState = { open: boolean; index: number; epoch: number }
let state: TourState = { open: false, index: 0, epoch: 0 }
const listeners = new Set<() => void>()
const set = (next: Partial<TourState>) => {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}
export const tour = {
  start: () => set({ open: true, index: 0, epoch: Date.now() }), // a unique id per run, so each run starts clean
  stop: () => set({ open: false }),
  go: (index: number) => set({ index: Math.max(0, Math.min(STEPS.length - 1, index)) }),
}
const useTour = () =>
  useSyncExternalStore(
    (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    () => state,
  )

/** In the console's top bar, only on the sandbox. */
export function StartDemoButton() {
  const { status } = useAppData()
  const t = useTour()
  if (!status?.demo || t.open) return null
  return (
    <Button size="sm" onClick={tour.start} className="gap-1.5">
      <Play className="size-3.5" /> Guided demo
    </Button>
  )
}

/* ------------------------------------------------------------------ spotlight */

function useSpotRect(id: string | undefined, key: unknown) {
  const [rect, setRect] = useState<DOMRect | null>(null)
  const scrolled = useRef<string | null>(null)
  useEffect(() => {
    setRect(null)
    scrolled.current = null
    if (!id) return
    let alive = true
    const tick = () => {
      if (!alive) return
      const el = document.querySelector<HTMLElement>(`[data-tour="${id}"]`)
      if (el) {
        if (scrolled.current !== id) {
          el.scrollIntoView({ block: "nearest", inline: "nearest" })
          scrolled.current = id
        }
        const r = el.getBoundingClientRect()
        setRect((prev) =>
          prev && Math.abs(prev.top - r.top) < 1 && Math.abs(prev.left - r.left) < 1 && Math.abs(prev.width - r.width) < 1 && Math.abs(prev.height - r.height) < 1
            ? prev
            : r,
        )
      } else {
        setRect(null)
      }
    }
    tick()
    const t = window.setInterval(tick, 250)
    return () => {
      alive = false
      window.clearInterval(t)
    }
  }, [id, key])
  return rect
}

/* ------------------------------------------------------------------ results */

const TOOL_LABEL: Record<string, string> = {
  search_memory: "search_memory",
  recent_activity: "recent_activity",
  find_workflows: "find_workflows",
  get_workflow: "get_workflow",
  reconstruct_day: "reconstruct_day",
  activity_summary: "activity_summary",
  request_access: "request_access",
  my_access: "my_access",
}

const UNIT: Record<string, [string, string]> = {
  find_workflows: ["workflow", "workflows"],
  get_workflow: ["workflow", "workflows"],
  reconstruct_day: ["work session", "work sessions"],
}

function DecisionLine({ r }: { r: DemoAgentResult }) {
  const d = r.result.decision
  const n = r.result.items?.length ?? 0
  const tone = d === "allow" ? "ok" : d === "consent_pending" ? "warn" : "bad"
  const text =
    d === "allow"
      ? n
        ? `Allowed · ${n} ${(UNIT[r.tool] ?? ["snippet", "snippets"])[n === 1 ? 0 : 1]}`
        : "Allowed · nothing in its scope matched"
      : d === "consent_pending"
        ? "Consent pending · nothing searched"
        : `Denied · ${reasonLabel(r.result.reason)}`
  const cls = { ok: "border-ok-bd bg-ok-bg text-ok-fg", warn: "border-warn-bd bg-warn-bg text-warn-fg", bad: "border-bad-bd bg-bad-bg text-bad-fg" }[tone]
  return <span className={cn("inline-flex items-center rounded-full border px-2 py-0.5 text-[11.5px] font-medium", cls)}>{text}</span>
}

export function AgentCall({ r, agentName }: { r: DemoAgentResult; agentName: (id: string) => string }) {
  const name = r.agent === "stranger" ? "Unregistered agent" : agentName(r.agent)
  const ask =
    (r.args.query as string) ||
    (r.args.reason as string) ||
    (r.tool === "recent_activity"
      ? "What was the user just doing?"
      : r.tool === "find_workflows"
        ? "What work does the user repeat, step by step?"
        : r.tool === "get_workflow"
          ? "Give me that workflow in full, with the evidence."
        : r.tool === "reconstruct_day"
          ? `What did the user work on ${(r.args.day as string) ?? "today"}?`
          : "")
  const rec = r.receipt
  const withheld = rec?.withheld?.count ?? 0
  const masked = rec ? Object.entries(rec.masked ?? {}) : []
  return (
    <div className="space-y-2 rounded-lg border bg-background p-3">
      <div className="flex items-center gap-2">
        <AgentAvatar name={name} className="size-6 text-[10px]" />
        <div className="min-w-0 text-[12.5px] leading-tight">
          <b className="font-semibold">{name}</b>
          <span className="text-muted-foreground">
            {" "}
            · {TOOL_LABEL[r.tool]} · {purposeLabel((r.args.purpose as string) ?? "")}
          </span>
        </div>
      </div>
      {ask && <p className="rounded-md bg-muted/60 px-2 py-1.5 text-[12.5px] italic">“{ask}”</p>}
      <DecisionLine r={r} />
      {r.result.message && r.result.decision !== "allow" && <p className="text-[12px] text-muted-foreground">{r.result.message}</p>}
      {(r.tool === "find_workflows" || r.tool === "get_workflow") && r.result.decision === "allow" ? (
        <WorkflowItems items={r.result.items as unknown as AgentWorkflow[]} full={r.tool === "get_workflow"} />
      ) : r.tool === "reconstruct_day" && r.result.decision === "allow" ? (
        <SessionItems items={r.result.items as unknown as AgentSession[]} />
      ) : !!r.result.items?.length && (
        <ul className="max-h-[210px] space-y-1.5 overflow-y-auto pr-1">
          {r.result.items.map((it, i) => (
            <li key={i} className="text-[12px] leading-snug">
              <span className="mr-1.5 font-mono text-[10.5px] text-muted-foreground">
                {it.time ? fmtTime(it.time) : ""} {it.app ?? it.speaker ?? ""}
              </span>
              <Masked text={it.text} />
            </li>
          ))}
        </ul>
      )}
      {r.result.note && <p className="text-[11.5px] text-muted-foreground italic">Note to the agent: {r.result.note}</p>}
      {rec && (
        <p className="border-t pt-1.5 text-[11.5px] text-muted-foreground">
          Receipt #{rec.seq}
          {rec.decision === "allow" && rec.tool !== "my_access" && (
            <>
              {" "}
              · released {rec.released.length} · withheld {withheld}
              {withheld > 0 &&
                ` (${Object.entries(rec.withheld.by_reason)
                  .map(([k, v]) => `${reasonLabel(k).toLowerCase()} ${v}`)
                  .join(", ")})`}
              {masked.length > 0 && ` · masked ${masked.map(([k, v]) => `${k} ${v}`).join(", ")}`}
              {rec.derived_from?.workflows != null && ` · ${rec.derived_from.released ?? 0} of ${rec.derived_from.workflows} workflows inside its access`}
            </>
          )}
        </p>
      )}
    </div>
  )
}

/** find_workflows / get_workflow, as the agent received them: shaped by its own access. */
function WorkflowItems({ items, full }: { items: AgentWorkflow[]; full?: boolean }) {
  if (!items?.length) return null
  return (
    <div className="max-h-[300px] space-y-2.5 overflow-y-auto pr-1">
      {items.map((w, i) => (
        <div key={i} className="text-[12px] leading-snug">
          {w.partial ? (
            <p className="rounded bg-warn-bg/60 px-1.5 py-0.5 text-[11.5px] text-warn-fg">
              {w.note} {w.steps_withheld ? `${w.steps_withheld} step${w.steps_withheld === 1 ? "" : "s"} withheld.` : ""}
            </p>
          ) : (
            <p className="font-semibold">
              {w.workflow}{" "}
              <span className="font-normal text-muted-foreground">
                · {w.frequency?.replace("Observed on ", "")}
                {w.typical_minutes != null && ` · ~${Math.round(w.typical_minutes)} min`}
                {w.quality && ` · ${w.quality} evidence`}
              </span>
            </p>
          )}
          {!w.partial && w.trigger && (
            <p className="text-[11.5px] text-muted-foreground">
              <Masked text={w.trigger} /> → <Masked text={w.outcome ?? ""} />
            </p>
          )}
          <ol className="mt-1 space-y-0.5">
            {w.steps.map((s) => (
              <li key={s.n} className="flex gap-1.5">
                <span className="w-3 shrink-0 text-right font-mono text-[10.5px] text-muted-foreground">{s.n}</span>
                <span className="min-w-0">
                  <b className="font-medium">{s.name}</b>
                  {s.apps?.length ? <span className="ml-1 font-mono text-[10.5px] text-muted-foreground">{s.apps.join(", ")}</span> : null}
                  {full &&
                    s.procedure?.map((p, j) => (
                      <span key={j} className="block text-[11.5px] text-muted-foreground">
                        {p.kind}: {p.detail}
                        {p.quote && (
                          <>
                            {" "}
                            · “<Masked text={p.quote} />”
                          </>
                        )}
                      </span>
                    ))}
                </span>
              </li>
            ))}
          </ol>
          {full && w.variations?.length ? (
            <p className="mt-1 rounded bg-muted/70 px-1.5 py-0.5 text-[11.5px]">
              Variation: <Masked text={w.variations[0]} />
            </p>
          ) : null}
        </div>
      ))}
    </div>
  )
}

function SessionItems({ items }: { items: AgentSession[] }) {
  if (!items?.length) return null
  return (
    <ul className="max-h-[230px] space-y-1.5 overflow-y-auto pr-1">
      {items.map((s, i) => (
        <li key={i} className="text-[12px] leading-snug">
          <span className="mr-1.5 font-mono text-[10.5px] text-muted-foreground">
            {s.from ? fmtTime(s.from) : ""} {s.minutes ? `${s.minutes} min` : ""}
          </span>
          <b className="font-semibold">{s.workflow ?? "Not part of a mapped workflow"}</b>
          {s.first?.text && (
            <span className="block text-muted-foreground">
              <Masked text={s.first.text} />
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

function Result({ res }: { res: StepResult }) {
  const { agentName } = useAppData()
  if (!res) return null
  return (
    <div className="space-y-2">
      {res.calls?.map((c, i) => <AgentCall key={i} r={c} agentName={agentName} />)}
      {res.node}
      {res.facts && (
        <ul className="space-y-1 rounded-lg border bg-background p-3 text-[12.5px]">
          {res.facts.map((f, i) => (
            <li key={i} className="flex gap-2">
              <span className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", f.tone === "bad" ? "bg-bad-dot" : f.tone === "warn" ? "bg-warn-dot" : "bg-ok-dot")} />
              <span>{f.text}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ chapters */

function ChapterMenu({ current, running }: { current: string; running: boolean }) {
  const [open, setOpen] = useState(false)
  const chapters = STEPS.reduce<{ name: string; index: number }[]>((acc, s, i) => {
    if (!acc.some((c) => c.name === s.chapter)) acc.push({ name: s.chapter, index: i })
    return acc
  }, [])
  return (
    <div className="relative min-w-0">
      <button
        onClick={() => setOpen((o) => !o)}
        disabled={running}
        className="flex max-w-full items-center gap-1 truncate text-[11.5px] font-semibold text-sky-600 hover:underline dark:text-sky-400"
        aria-label="Jump to a chapter"
      >
        <span className="truncate">{current}</span> <ChevronDown className="size-3 shrink-0" />
      </button>
      {open && (
        <ul className="absolute bottom-6 left-0 z-10 max-h-[60vh] w-[300px] overflow-y-auto rounded-lg border bg-popover p-1 shadow-lg">
          {chapters.map((c) => (
            <li key={c.name}>
              <button
                onClick={() => {
                  setOpen(false)
                  tour.go(c.index)
                }}
                className={cn(
                  "w-full rounded px-2 py-1 text-left text-[12px] hover:bg-accent",
                  c.name === current && "bg-accent font-medium",
                )}
              >
                {c.name}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ overlay */

export function TourOverlay() {
  const t = useTour()
  const { refresh, status } = useAppData()
  const [results, setResults] = useState<Record<number, StepResult>>({})
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const memo = useRef<RunCtx["memo"]>({})
  const lastEpoch = useRef(0)
  const panelRef = useRef<HTMLDivElement>(null)

  // A new run starts clean.
  if (t.epoch !== lastEpoch.current) {
    lastEpoch.current = t.epoch
    memo.current = {}
    if (Object.keys(results).length) setResults({})
  }

  const step = STEPS[t.index]

  const enter = useCallback(
    async (index: number, runIt: boolean) => {
      const s = STEPS[index]
      setError(null)
      if (runIt && s.run && results[index] === undefined) {
        setRunning(true)
        try {
          const res = await s.run({ memo: memo.current, status })
          setResults((r) => ({ ...r, [index]: res ?? null }))
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e))
        } finally {
          setRunning(false)
          refresh()
        }
      }
      const route = typeof s.route === "function" ? s.route(memo.current) : s.route
      if (route !== undefined) window.location.hash = `#${route}`
    },
    [results, refresh, status],
  )

  // Run the current step's action when it is first reached.
  const ran = useRef<string>("")
  useEffect(() => {
    if (!t.open) return
    const key = `${t.epoch}:${t.index}`
    if (ran.current === key) return
    ran.current = key
    void enter(t.index, true)
  }, [t.open, t.index, t.epoch, enter])

  const next = useCallback(() => {
    if (running) return
    if (t.index < STEPS.length - 1) tour.go(t.index + 1)
  }, [running, t.index])
  const back = useCallback(() => {
    if (running || t.index === 0) return
    tour.go(t.index - 1)
  }, [running, t.index])

  useEffect(() => {
    if (!t.open) return
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable)) return
      if (e.key === "ArrowRight" || e.key === "Enter") {
        e.preventDefault()
        next()
      } else if (e.key === "ArrowLeft") {
        e.preventDefault()
        back()
      } else if (e.key === "Escape") {
        tour.stop()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [t.open, next, back])

  const rect = useSpotRect(t.open ? step?.spot : undefined, `${t.epoch}:${t.index}:${running}`)

  // Keep the panel off the spotlight: bottom-right by default, bottom-left when the spot sits there.
  const [side, setSide] = useState<"right" | "left">("right")
  useLayoutEffect(() => {
    if (!rect) return setSide("right")
    const w = window.innerWidth
    const panelW = Math.min(420, w - 32)
    const overlapsRight = rect.right > w - panelW - 24 && rect.bottom > window.innerHeight - 420
    setSide(overlapsRight && rect.left > panelW + 24 ? "left" : "right")
  }, [rect])

  if (!t.open || !step) return null
  const chapterSteps = STEPS.filter((s) => s.chapter === step.chapter)
  const inChapter = chapterSteps.indexOf(step) + 1
  const last = t.index === STEPS.length - 1

  return (
    <>
      {rect && (
        <div
          aria-hidden
          className="tour-spot pointer-events-none fixed z-[60] rounded-xl transition-all duration-300 motion-reduce:transition-none"
          style={{ top: rect.top - 6, left: rect.left - 6, width: rect.width + 12, height: rect.height + 12 }}
        />
      )}
      <div
        ref={panelRef}
        role="dialog"
        aria-label="Guided demo"
        className={cn(
          "fixed bottom-4 z-[70] flex max-h-[min(78vh,720px)] w-[min(420px,calc(100vw-32px))] flex-col rounded-xl border bg-card text-card-foreground shadow-2xl",
          side === "right" ? "right-4" : "left-4",
        )}
      >
        <div className="flex items-center gap-2 border-b px-4 py-2.5">
          <ChapterMenu current={step.chapter} running={running} />
          {chapterSteps.length > 1 && (
            <span className="text-[11px] text-muted-foreground tabular">
              {inChapter}/{chapterSteps.length}
            </span>
          )}
          <span className="ml-auto text-[11px] text-muted-foreground tabular">
            {t.index + 1} / {STEPS.length}
          </span>
          <button
            onClick={tour.stop}
            className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            aria-label="Close the guided demo"
          >
            <X className="size-4" />
          </button>
        </div>
        <div className="h-1 w-full bg-muted">
          <div className="h-1 bg-sky-500 transition-all" style={{ width: `${((t.index + 1) / STEPS.length) * 100}%` }} />
        </div>

        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
          <h2 className="text-[17px] leading-snug font-semibold text-balance">{step.title}</h2>
          <div className="space-y-2 text-[13.5px] leading-relaxed text-foreground/90">{step.body}</div>
          {running && (
            <p className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> {step.runningText ?? "Running on the live system…"}
            </p>
          )}
          {error && <p className="rounded-md border border-bad-bd bg-bad-bg px-2.5 py-2 text-[12.5px] text-bad-fg">{error}</p>}
          {!running && <Result res={results[t.index] ?? null} />}
          {step.point && !running && (
            <p className="rounded-md border-l-2 border-sky-500 bg-sky-500/5 py-1.5 pr-2 pl-2.5 text-[12.5px]">
              <b className="font-semibold">Point out: </b>
              {step.point}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 border-t px-4 py-2.5">
          <Button variant="ghost" size="sm" onClick={back} disabled={t.index === 0 || running}>
            <ArrowLeft /> Back
          </Button>
          <span className="hidden text-[11px] text-muted-foreground sm:inline">← → keys</span>
          {last ? (
            <Button size="sm" className="ml-auto" onClick={tour.start}>
              <RotateCcw /> Restart demo
            </Button>
          ) : (
            <Button size="sm" className="ml-auto" onClick={next} disabled={running}>
              {running ? <Loader2 className="animate-spin" /> : null} Next <ArrowRight />
            </Button>
          )}
        </div>
      </div>
    </>
  )
}
