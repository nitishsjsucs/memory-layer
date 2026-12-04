/**
 * The guided demo: the main path, one story in order, and "More", short use cases each on its own, on the live
 * sandbox (memoryd dev).
 *
 * Each step runs a real action once when it is first reached (an agent asking memoryd, a replay, a share, a Forget),
 * moves the console to the right screen and spotlights the part worth pointing at. Back revisits a step without running
 * it again; choosing a chapter from the menu runs it afresh, doing its own setup. Presenter notes stay hidden until the
 * Notes button or P shows them. Only available when memoryd says it is the sandbox (status.demo).
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react"
import { ArrowLeft, ArrowRight, ChevronDown, Loader2, NotebookPen, RotateCcw, X } from "lucide-react"
import { refreshAppData } from "@/lib/app-data"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Result, type StepResult } from "./results"
import { TourError } from "./ensure"
import { chaptersOf, MAIN, MORE, type Memo, type Step } from "./steps"
import { tour, useTour, type Track } from "./store"

const LISTS: Record<Track, Step[]> = { main: MAIN, more: MORE }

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

/* ------------------------------------------------------------------ chapters */

/** The chapter menu: the main path's chapters, numbered, then the "More" use cases. Choosing one runs it afresh. */
function ChapterMenu({ track, current, running, onPick }: { track: Track; current: string; running: boolean; onPick: (track: Track, index: number) => void }) {
  const main = chaptersOf(MAIN)
  const more = chaptersOf(MORE)
  const label = track === "main" ? `${main.findIndex((c) => c.name === current) + 1}. ${current}` : `More: ${current}`
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild disabled={running}>
        <button
          type="button"
          className="flex max-w-full min-w-0 items-center gap-1 truncate rounded-sm text-xs font-semibold text-sky-600 hover:underline disabled:opacity-60 dark:text-sky-400"
          aria-label={`Chapter: ${label}. Choose a chapter`}
        >
          <span className="truncate">{label}</span> <ChevronDown className="size-3 shrink-0" aria-hidden />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" className="z-[80] max-h-[70vh] w-[300px] overflow-y-auto">
        <DropdownMenuLabel className="text-xs">Main path</DropdownMenuLabel>
        {main.map((c, i) => (
          <DropdownMenuItem
            key={c.name}
            className={cn("text-xs", track === "main" && c.name === current && "font-semibold")}
            onSelect={() => onPick("main", c.index)}
          >
            <span className="w-5 text-right text-muted-foreground tabular">{i + 1}.</span> {c.name}
            {i === 0 && <span className="ml-auto text-muted-foreground">resets the sandbox</span>}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuLabel className="text-xs">More, each on its own</DropdownMenuLabel>
        {more.map((c) => (
          <DropdownMenuItem
            key={c.name}
            className={cn("text-xs", track === "more" && c.name === current && "font-semibold")}
            onSelect={() => onPick("more", c.index)}
          >
            {c.name}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/* ------------------------------------------------------------------ keys */

/** Keys that move the tour, unless the owner is typing or using a control that arrows already move. */
const ARROW_WIDGETS =
  "input, textarea, select, [contenteditable=''], [contenteditable='true'], [role=slider], [role=tablist], [role=tab], [role=radiogroup], [role=radio], [role=menu], [role=menuitem], [role=menuitemradio], [role=listbox], [role=option], [role=grid], [role=combobox], [role=tree], [role=toolbar], [data-slot=toggle-group]"
const TYPING = "input, textarea, select, [contenteditable=''], [contenteditable='true']"
/** A dialog of the page's own (the share preview, a confirm): keys inside it are its own. */
const OTHER_DIALOG = "[role=dialog]:not([data-tour-panel]), [role=alertdialog]"

/* ------------------------------------------------------------------ where the panel goes */

const EDGE = 16 // from the window's edges
const GAP = 12 // between the panel and the spotlight's ring
const MIN_H = 220 // shorter than this, a panel above or below the spot is not worth it
const MIN_W = 300 // narrower than this, a panel beside the spot is not worth it
const MAX_W = 420

interface Placement {
  v: "top" | "bottom"
  h: "left" | "right"
  /** Set when the panel must be shorter (above or below a wide spot) or narrower (beside a tall one) to stay clear. */
  maxHeight?: number
  width?: number
}

const DEFAULT_PLACEMENT: Placement = { v: "bottom", h: "right" }

function placementStyle(p: Placement): CSSProperties {
  return {
    [p.v]: EDGE,
    [p.h]: EDGE,
    ...(p.maxHeight !== undefined && { maxHeight: p.maxHeight }),
    ...(p.width !== undefined && { width: p.width }),
  }
}

/**
 * Where the panel can sit without covering the spotlight `spot` (its ring included), for a panel that wants
 * `wantH` px in a `w`×`h` window. In order: a corner that is clear (bottom-right first); above or below the spot with
 * the panel cut to the room there (its body scrolls), when the spot is wide; beside the spot, narrower, when it is
 * tall; and only when none of those leaves enough room, bottom-right over it.
 */
function placePanel(spot: DOMRect, wantH: number, w: number, h: number): Placement {
  const s = { top: spot.top - 6 - GAP, bottom: spot.bottom + 6 + GAP, left: spot.left - 6 - GAP, right: spot.right + 6 + GAP }
  const pw = Math.min(MAX_W, w - 2 * EDGE)
  const ph = Math.min(wantH, h * 0.78, 720)
  const clear = (x0: number, x1: number, y0: number, y1: number) => x1 <= s.left || x0 >= s.right || y1 <= s.top || y0 >= s.bottom
  const corners: Placement[] = [
    { v: "bottom", h: "right" },
    { v: "bottom", h: "left" },
    { v: "top", h: "right" },
    { v: "top", h: "left" },
  ]
  for (const c of corners) {
    const x0 = c.h === "right" ? w - EDGE - pw : EDGE
    const y0 = c.v === "bottom" ? h - EDGE - ph : EDGE
    if (clear(x0, x0 + pw, y0, y0 + ph)) return c
  }
  const below = h - EDGE - s.bottom
  const above = s.top - EDGE
  if (Math.max(below, above) >= MIN_H) {
    const cap = Math.min(h * 0.78, 720)
    return below >= above || below >= ph
      ? { v: "bottom", h: "right", maxHeight: Math.min(below, cap) }
      : { v: "top", h: "right", maxHeight: Math.min(above, cap) }
  }
  const rightRoom = w - EDGE - s.right
  const leftRoom = s.left - EDGE
  if (Math.max(rightRoom, leftRoom) >= MIN_W) {
    return rightRoom >= leftRoom
      ? { v: "bottom", h: "right", width: Math.min(MAX_W, rightRoom) }
      : { v: "bottom", h: "left", width: Math.min(MAX_W, leftRoom) }
  }
  return DEFAULT_PLACEMENT
}

/** The guided demo's panel and spotlight. Loaded on demand (console.tsx) and mounted only while the demo is open. */
export default function TourOverlay() {
  const t = useTour()
  const steps = LISTS[t.track]
  const [results, setResults] = useState<Record<string, StepResult>>({})
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<{ text: string; retry: boolean } | null>(null)
  const [visit, setVisit] = useState(0)
  const memo = useRef<Memo>({})
  const lastEpoch = useRef(0)
  const panelRef = useRef<HTMLDivElement>(null)

  // A new run (Start over) starts clean.
  if (t.epoch !== lastEpoch.current) {
    lastEpoch.current = t.epoch
    memo.current = {}
    if (Object.keys(results).length) setResults({})
  }

  const index = Math.min(t.index, steps.length - 1)
  const step = steps[index]
  const key = `${t.track}:${index}`

  // The panel takes focus when the demo opens and gives it back when it closes.
  useEffect(() => {
    const before = document.activeElement instanceof HTMLElement ? document.activeElement : null
    panelRef.current?.focus()
    return () => {
      if (before && before.isConnected) before.focus()
      else document.querySelector<HTMLElement>("main")?.focus()
    }
  }, [])

  // Moving on (or closing) undoes what a step put on screen for itself.
  useEffect(() => () => step?.leave?.(), [step])

  const go = useCallback((s: Step) => {
    const route = typeof s.route === "function" ? s.route(memo.current) : s.route
    if (route !== undefined) window.location.hash = `#${route}`
  }, [])

  const enter = useCallback(
    async (s: Step, k: string, runIt: boolean) => {
      setError(null)
      if (typeof s.route === "string") go(s)
      s.onEnter?.(memo.current)
      if (runIt && s.run) {
        setRunning(true)
        try {
          const res = await s.run({ memo: memo.current })
          setResults((r) => ({ ...r, [k]: res ?? null }))
        } catch (e) {
          setError({ text: e instanceof Error ? e.message : String(e), retry: true })
          if (!(e instanceof TourError)) console.error(e)
        } finally {
          setRunning(false)
          refreshAppData()
        }
      }
      if (typeof s.route === "function") go(s)
    },
    [go],
  )

  // Run the current step's action when it is first reached in this run (or afresh, when its chapter was chosen).
  const ran = useRef("")
  useEffect(() => {
    const k = `${t.epoch}:${key}:${visit}`
    if (ran.current === k || !step) return
    ran.current = k
    void enter(step, key, results[key] === undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, t.epoch, visit])

  const retry = () => {
    if (!running && step) void enter(step, key, true)
  }
  const next = useCallback(() => {
    if (running) return
    if (index < steps.length - 1) tour.go(index + 1)
  }, [running, index, steps.length])
  const back = useCallback(() => {
    if (running || index === 0) return
    tour.go(index - 1)
  }, [running, index])
  const pick = (track: Track, i: number) => {
    const list = LISTS[track]
    const chapter = list[i].chapter
    // the chapter runs afresh: its steps' earlier results are dropped, and its first step does its own setup
    setResults((r) => Object.fromEntries(Object.entries(r).filter(([k]) => !(k.startsWith(`${track}:`) && list[Number(k.split(":")[1])]?.chapter === chapter))))
    setVisit((v) => v + 1)
    if (i === 0 && track === "main") tour.start()
    else tour.go(i, track)
  }

  // ← and → move between steps, P shows or hides the presenter notes, and Escape closes, unless something else on the
  // page handles the key: a text field, a control arrows already move (the timeline, tabs, toggles, menus), or a dialog
  // of the page's own. The arrows are taken before the page's own shortcuts see them (the review bar's → moves to the
  // next workflow), so → always means the next step here. Enter is left to whatever has focus.
  useEffect(() => {
    const onArrow = (e: KeyboardEvent) => {
      if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return
      if (e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey || e.shiftKey) return
      const el = e.target instanceof Element ? e.target : null
      if (el?.closest(ARROW_WIDGETS) || el?.closest(OTHER_DIALOG)) return
      e.preventDefault()
      if (e.key === "ArrowRight") next()
      else back()
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.altKey || e.metaKey || e.ctrlKey) return
      const el = e.target instanceof Element ? e.target : null
      if (el?.closest(TYPING)) return
      if (e.key === "Escape") tour.stop()
      else if (e.key.toLowerCase() === "p" && !e.shiftKey && !el?.closest("[role=menu], [role=listbox], [role=combobox]")) {
        e.preventDefault()
        tour.toggleNotes()
      }
    }
    window.addEventListener("keydown", onArrow, true)
    window.addEventListener("keydown", onKey)
    return () => {
      window.removeEventListener("keydown", onArrow, true)
      window.removeEventListener("keydown", onKey)
    }
  }, [next, back])

  const rect = useSpotRect(step?.spot, `${t.epoch}:${key}:${running}`)

  // Keep the panel off the spotlight (placePanel): a free corner, else above or below a wide spot with a shorter
  // panel, else beside a tall one. Measured again whenever the spot moves or the step's content changes.
  const bodyRef = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState<Placement>(DEFAULT_PLACEMENT)
  const result = results[key]
  useLayoutEffect(() => {
    const panel = panelRef.current
    if (!rect || !panel) return setPlace(DEFAULT_PLACEMENT)
    const body = bodyRef.current
    // the height the panel wants: what it shows now, plus what its scrolling body holds out of sight
    const natural = panel.offsetHeight + (body ? body.scrollHeight - body.clientHeight : 0)
    setPlace(placePanel(rect, natural, window.innerWidth, window.innerHeight))
  }, [rect, running, result, error, key, t.notes])

  if (!step) return null
  const chapterSteps = steps.filter((s) => s.chapter === step.chapter)
  const inChapter = chapterSteps.indexOf(step) + 1
  const last = index === steps.length - 1
  const where = t.track === "main" ? `Step ${index + 1} of ${steps.length}` : `More, ${index + 1} of ${steps.length}`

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
        data-tour-panel=""
        aria-labelledby="tour-step-title"
        aria-describedby="tour-step-body"
        tabIndex={-1}
        style={placementStyle(place)}
        className="pointer-events-auto fixed z-[70] flex max-h-[min(78vh,720px)] w-[min(420px,calc(100vw-32px))] flex-col rounded-xl border bg-card text-card-foreground shadow-2xl outline-none"
      >
        <p className="sr-only" aria-live="polite">
          Guided demo, {where}: {step.title}
        </p>
        <div className="flex items-center gap-2 border-b px-4 py-2.5">
          <ChapterMenu track={t.track} current={step.chapter} running={running} onPick={pick} />
          {chapterSteps.length > 1 && (
            <span className="text-xs text-muted-foreground tabular" aria-label={`step ${inChapter} of ${chapterSteps.length} in this chapter`}>
              {inChapter}/{chapterSteps.length}
            </span>
          )}
          <span className="ml-auto text-xs text-muted-foreground tabular" aria-hidden>
            {t.track === "main" ? `${index + 1} / ${steps.length}` : "More"}
          </span>
          <button
            type="button"
            onClick={tour.toggleNotes}
            aria-pressed={t.notes}
            title="Presenter notes (P)"
            className={cn(
              "flex items-center gap-1 rounded px-1.5 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground",
              t.notes && "bg-accent text-foreground",
            )}
          >
            <NotebookPen className="size-3.5" aria-hidden /> Notes
          </button>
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
          <div className="h-1 bg-sky-500 transition-all motion-reduce:transition-none" style={{ width: `${((index + 1) / steps.length) * 100}%` }} />
        </div>

        <div ref={bodyRef} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-3">
          <h2 id="tour-step-title" className="text-[17px] leading-snug font-semibold text-balance">
            {step.title}
          </h2>
          <div id="tour-step-body" className="space-y-2 text-[13.5px] leading-relaxed text-foreground/90">
            {step.body}
          </div>
          {t.notes && step.note && (
            <p className="rounded-md border-l-2 border-sky-500 bg-sky-500/5 py-1.5 pr-2 pl-2.5 text-[12.5px]">
              <b className="font-semibold">Presenter: </b>
              {step.note}
            </p>
          )}
          {running && (
            <p role="status" className="flex items-center gap-2 text-[12.5px] text-muted-foreground">
              <Loader2 className="size-4 animate-spin motion-reduce:animate-none" aria-hidden /> {step.runningText ?? "Running on the live sandbox…"}
            </p>
          )}
          {error && (
            <div role="alert" className="space-y-2 rounded-md border border-bad-bd bg-bad-bg px-2.5 py-2 text-[12.5px] text-bad-fg">
              <p>{error.text}</p>
              {error.retry && (
                <Button size="xs" variant="outline" onClick={retry}>
                  <RotateCcw aria-hidden /> Retry
                </Button>
              )}
            </div>
          )}
          {!running && <Result res={result ?? null} />}
        </div>

        <div className="flex items-center gap-2 border-t px-4 py-2.5">
          <Button variant="ghost" size="sm" onClick={back} disabled={index === 0 || running}>
            <ArrowLeft aria-hidden /> Back
          </Button>
          <span className="hidden text-xs text-muted-foreground sm:inline" aria-hidden>
            ← → · P notes
          </span>
          {last ? (
            t.track === "main" ? (
              <Button size="sm" className="ml-auto" onClick={() => pick("main", 0)} disabled={running}>
                <RotateCcw aria-hidden /> Start over
              </Button>
            ) : (
              <Button size="sm" className="ml-auto" onClick={tour.stop}>
                Close
              </Button>
            )
          ) : (
            <Button size="sm" className="ml-auto" onClick={next} disabled={running}>
              {running ? <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden /> : null} Next <ArrowRight aria-hidden />
            </Button>
          )}
        </div>
      </div>
    </>
  )
}
