/**
 * The guided demo: a step-by-step walk through every use case, on the live sandbox (memoryd dev).
 *
 * Each step can run a real action (an agent asking memoryd, approving consent, pausing, forgetting), move the console
 * to the right screen, and spotlight the part worth pointing at. Next runs the step's action once; Back revisits a
 * step without running it again. Only available when memoryd says it is the sandbox (status.demo).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react"
import { ArrowLeft, ArrowRight, ChevronDown, Loader2, RotateCcw, X } from "lucide-react"
import type { DemoAgentResult, ReleasedSession, ReleasedWorkflow } from "@/lib/api"
import { getAppState, refreshAppData, useAgentName } from "@/lib/app-data"
import { fmtTime, purposeLabel, reasonLabel } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { AgentAvatar } from "@/components/bits"
import { Masked } from "./masked"
import { STEPS, type StepResult, type RunCtx } from "./steps"
import { tour, useTour } from "./store"

/* ------------------------------------------------------------------ spotlight */

const SPOT_STEP_MS = 250
/** Stop measuring once the target has kept still this long; scrolling, resizing or DOM changes start it again. */
const SPOT_STABLE_MS = 1500

const sameRect = (a: DOMRect, b: DOMRect) =>
  Math.abs(a.top - b.top) < 1 && Math.abs(a.left - b.left) < 1 && Math.abs(a.width - b.width) < 1 && Math.abs(a.height - b.height) < 1

/** Where the spotlit element is. Measures while it moves or loads, then rests until something on the page changes. */
function useSpotRect(id: string | undefined, key: unknown) {
  const [rect, setRect] = useState<DOMRect | null>(null)
  useEffect(() => {
    setRect(null)
    if (!id) return
    let alive = true
    let scrolled = false
    let last: DOMRect | null = null
    let found = false
    let stableSince = performance.now()
    let timer = 0

    const measure = () => {
      timer = 0
      if (!alive) return
      const el = document.querySelector<HTMLElement>(`[data-tour="${id}"]`)
      const now = performance.now()
      if (el) {
        if (!scrolled) {
          el.scrollIntoView({ block: "nearest", inline: "nearest" })
          scrolled = true
        }
        const r = el.getBoundingClientRect()
        if (!last || !sameRect(last, r)) {
          last = r
          stableSince = now
          setRect(r)
        }
        found = true
      } else if (found || last) {
        found = false
        last = null
        stableSince = now
        setRect(null)
      }
      if (now - stableSince < SPOT_STABLE_MS) timer = window.setTimeout(measure, SPOT_STEP_MS)
    }
    const arm = () => {
      stableSince = performance.now()
      if (!timer) timer = window.setTimeout(measure, 0)
    }

    measure()
    const mo = new MutationObserver(arm)
    mo.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class", "style", "hidden"] })
    window.addEventListener("resize", arm)
    window.addEventListener("scroll", arm, true)
    return () => {
      alive = false
      window.clearTimeout(timer)
      mo.disconnect()
      window.removeEventListener("resize", arm)
      window.removeEventListener("scroll", arm, true)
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
  return <span className={cn("inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium", cls)}>{text}</span>
}

function AgentCall({ r, agentName }: { r: DemoAgentResult; agentName: (id: string) => string }) {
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
        <AgentAvatar name={name} className="size-6 text-xs" />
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
        <WorkflowItems items={r.result.items as unknown as ReleasedWorkflow[]} full={r.tool === "get_workflow"} />
      ) : r.tool === "reconstruct_day" && r.result.decision === "allow" ? (
        <SessionItems items={r.result.items as unknown as ReleasedSession[]} />
      ) : !!r.result.items?.length && (
        <ul className="max-h-[210px] space-y-1.5 overflow-y-auto pr-1">
          {r.result.items.map((it, i) => (
            <li key={i} className="text-[12px] leading-snug">
              <span className="mr-1.5 font-mono text-xs text-muted-foreground">
                {it.time ? fmtTime(it.time) : ""} {it.app ?? it.speaker ?? ""}
              </span>
              <Masked text={it.text} />
            </li>
          ))}
        </ul>
      )}
      {r.result.note && <p className="text-xs text-muted-foreground italic">Note to the agent: {r.result.note}</p>}
      {rec && (
        <p className="border-t pt-1.5 text-xs text-muted-foreground">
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
function WorkflowItems({ items, full }: { items: ReleasedWorkflow[]; full?: boolean }) {
  if (!items?.length) return null
  return (
    <div className="max-h-[300px] space-y-2.5 overflow-y-auto pr-1">
      {items.map((w, i) => (
        <div key={i} className="text-[12px] leading-snug">
          {w.partial ? (
            <p className="rounded bg-warn-bg/60 px-1.5 py-0.5 text-xs text-warn-fg">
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
            <p className="text-xs text-muted-foreground">
              <Masked text={w.trigger} /> → <Masked text={w.outcome ?? ""} />
            </p>
          )}
          <ol className="mt-1 space-y-0.5">
            {w.steps.map((s) => (
              <li key={s.n} className="flex gap-1.5">
                <span className="w-4 shrink-0 text-right font-mono text-xs text-muted-foreground">{s.n}</span>
                <span className="min-w-0">
                  <b className="font-medium">{s.name}</b>
                  {s.apps?.length ? <span className="ml-1 font-mono text-xs text-muted-foreground">{s.apps.join(", ")}</span> : null}
                  {full &&
                    s.procedure?.map((p, j) => (
                      <span key={j} className="block text-xs text-muted-foreground">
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
            <p className="mt-1 rounded bg-muted/70 px-1.5 py-0.5 text-xs">
              Variation: <Masked text={w.variations[0]} />
            </p>
          ) : null}
        </div>
      ))}
    </div>
  )
}

function SessionItems({ items }: { items: ReleasedSession[] }) {
  if (!items?.length) return null
  return (
    <ul className="max-h-[230px] space-y-1.5 overflow-y-auto pr-1">
      {items.map((s, i) => (
        <li key={i} className="text-[12px] leading-snug">
          <span className="mr-1.5 font-mono text-xs text-muted-foreground">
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
  const agentName = useAgentName()
  if (!res) return null
  return (
    <div className="space-y-2">
      {res.calls?.map((c, i) => <AgentCall key={i} r={c} agentName={agentName} />)}
      {res.node}
      {res.facts && (
        <ul className="space-y-1 rounded-lg border bg-background p-3 text-[12.5px]">
          {res.facts.map((f, i) => (
            <li key={i} className="flex gap-2">
              <span aria-hidden className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", f.tone === "bad" ? "bg-bad-dot" : f.tone === "warn" ? "bg-warn-dot" : "bg-ok-dot")} />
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
  const chapters = STEPS.reduce<{ name: string; index: number }[]>((acc, s, i) => {
    if (!acc.some((c) => c.name === s.chapter)) acc.push({ name: s.chapter, index: i })
    return acc
  }, [])
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild disabled={running}>
        <button
          type="button"
          className="flex max-w-full min-w-0 items-center gap-1 truncate rounded-sm text-xs font-semibold text-sky-600 hover:underline disabled:opacity-60 dark:text-sky-400"
          aria-label={`Chapter: ${current}. Jump to a chapter`}
        >
          <span className="truncate">{current}</span> <ChevronDown className="size-3 shrink-0" aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="z-[80] max-h-[60vh] w-[300px]">
        <DropdownMenuRadioGroup
          value={current}
          onValueChange={(name) => {
            const c = chapters.find((x) => x.name === name)
            if (c) tour.go(c.index)
          }}
        >
          {chapters.map((c) => (
            <DropdownMenuRadioItem key={c.name} value={c.name} className="text-xs">
              {c.name}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/* ------------------------------------------------------------------ overlay */

/** Keys that move the tour, unless the owner is typing or using a control that arrows already move. */
const ARROW_WIDGETS =
  "input, textarea, select, [contenteditable=''], [contenteditable='true'], [role=slider], [role=tablist], [role=tab], [role=radiogroup], [role=radio], [role=menu], [role=menuitem], [role=menuitemradio], [role=listbox], [role=option], [role=grid], [role=combobox], [role=tree], [role=toolbar], [data-slot=toggle-group]"
const TYPING = "input, textarea, select, [contenteditable=''], [contenteditable='true']"

/** The guided demo's panel and spotlight. Loaded on demand (console.tsx) and mounted only while the demo is open. */
export default function TourOverlay() {
  const t = useTour()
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

  const index = Math.min(t.index, STEPS.length - 1)
  const step = STEPS[index]

  // The panel takes focus when the demo opens and gives it back when it closes.
  useEffect(() => {
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null
    panelRef.current?.focus()
    return () => {
      if (before && before.isConnected) before.focus()
      else document.querySelector<HTMLElement>("main")?.focus()
    }
  }, [])

  const enter = useCallback(
    async (i: number, runIt: boolean) => {
      const s = STEPS[i]
      setError(null)
      if (runIt && s.run && results[i] === undefined) {
        setRunning(true)
        try {
          const res = await s.run({ memo: memo.current, status: getAppState().status })
          setResults((r) => ({ ...r, [i]: res ?? null }))
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e))
        } finally {
          setRunning(false)
          refreshAppData()
        }
      }
      const route = typeof s.route === "function" ? s.route(memo.current) : s.route
      if (route !== undefined) window.location.hash = `#${route}`
    },
    [results],
  )

  // Run the current step's action when it is first reached.
  const ran = useRef<string>("")
  useEffect(() => {
    const key = `${t.epoch}:${index}`
    if (ran.current === key) return
    ran.current = key
    void enter(index, true)
  }, [index, t.epoch, enter])

  const next = useCallback(() => {
    if (running) return
    if (index < STEPS.length - 1) tour.go(index + 1)
  }, [running, index])
  const back = useCallback(() => {
    if (running || index === 0) return
    tour.go(index - 1)
  }, [running, index])

  // ← and → move between steps and Escape closes, unless something else on the page handles the key: a text field,
  // a control arrows already move (the timeline, tabs, toggles, menus), or an open dialog or menu (which marks Escape
  // as handled). Enter is left to whatever has focus.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey) return
      const el = e.target instanceof Element ? e.target : null
      if (e.key === "Escape") {
        if (el?.closest(TYPING)) return
        tour.stop()
      } else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        if (e.shiftKey || el?.closest(ARROW_WIDGETS)) return
        e.preventDefault()
        if (e.key === "ArrowRight") next()
        else back()
      }
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [next, back])

  const rect = useSpotRect(step?.spot, `${t.epoch}:${index}:${running}`)

  // Keep the panel off the spotlight: bottom-right by default, bottom-left when the spot sits there.
  const [side, setSide] = useState<"right" | "left">("right")
  useLayoutEffect(() => {
    if (!rect) return setSide("right")
    const w = window.innerWidth
    const panelW = Math.min(420, w - 32)
    const overlapsRight = rect.right > w - panelW - 24 && rect.bottom > window.innerHeight - 420
    setSide(overlapsRight && rect.left > panelW + 24 ? "left" : "right")
  }, [rect])

  if (!step) return null
  const chapterSteps = STEPS.filter((s) => s.chapter === step.chapter)
  const inChapter = chapterSteps.indexOf(step) + 1
  const last = index === STEPS.length - 1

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
        aria-labelledby="tour-step-title"
        aria-describedby="tour-step-body"
        tabIndex={-1}
        className={cn(
          "fixed bottom-4 z-[70] flex max-h-[min(78vh,720px)] w-[min(420px,calc(100vw-32px))] flex-col rounded-xl border bg-card text-card-foreground shadow-2xl outline-none",
          side === "right" ? "right-4" : "left-4",
        )}
      >
        <p className="sr-only" aria-live="polite">
          Guided demo, step {index + 1} of {STEPS.length}: {step.title}
        </p>
        <div className="flex items-center gap-2 border-b px-4 py-2.5">
          <ChapterMenu current={step.chapter} running={running} />
          {chapterSteps.length > 1 && (
            <span className="text-xs text-muted-foreground tabular" aria-label={`step ${inChapter} of ${chapterSteps.length} in this chapter`}>
              {inChapter}/{chapterSteps.length}
            </span>
          )}
          <span className="ml-auto text-xs text-muted-foreground tabular" aria-hidden>
            {index + 1} / {STEPS.length}
          </span>
          <button
            type="button"
            onClick={tour.stop}
            className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            aria-label="Close the guided demo"
          >
            <X className="size-4" aria-hidden />
          </button>
        </div>
        <div className="h-1 w-full bg-muted" aria-hidden>
          <div className="h-1 bg-sky-500 transition-all" style={{ width: `${((index + 1) / STEPS.length) * 100}%` }} />
        </div>

        <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
          <h2 id="tour-step-title" className="text-[17px] leading-snug font-semibold text-balance">
            {step.title}
          </h2>
          <div id="tour-step-body" className="space-y-2 text-[13.5px] leading-relaxed text-foreground/90">
            {step.body}
          </div>
          {running && (
            <p role="status" className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
              <Loader2 className="size-4 animate-spin" aria-hidden /> {step.runningText ?? "Running on the live system…"}
            </p>
          )}
          {error && (
            <p role="alert" className="rounded-md border border-bad-bd bg-bad-bg px-2.5 py-2 text-[12.5px] text-bad-fg">
              {error}
            </p>
          )}
          {!running && <Result res={results[index] ?? null} />}
          {step.point && !running && (
            <p className="rounded-md border-l-2 border-sky-500 bg-sky-500/5 py-1.5 pr-2 pl-2.5 text-[12.5px]">
              <b className="font-semibold">Point out: </b>
              {step.point}
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 border-t px-4 py-2.5">
          <Button variant="ghost" size="sm" onClick={back} disabled={index === 0 || running}>
            <ArrowLeft aria-hidden /> Back
          </Button>
          <span className="hidden text-xs text-muted-foreground sm:inline" aria-hidden>
            ← → keys
          </span>
          {last ? (
            <Button size="sm" className="ml-auto" onClick={tour.start}>
              <RotateCcw aria-hidden /> Restart demo
            </Button>
          ) : (
            <Button size="sm" className="ml-auto" onClick={next} disabled={running}>
              {running ? <Loader2 className="animate-spin" aria-hidden /> : null} Next <ArrowRight aria-hidden />
            </Button>
          )}
        </div>
      </div>
    </>
  )
}
