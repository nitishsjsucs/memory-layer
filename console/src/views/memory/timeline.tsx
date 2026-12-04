import { memo, useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react"
import type { LensMoment, Moment, Source } from "@/lib/api"
import { addDays, fmtTime, reasonLabel, SOURCE_LABEL } from "@/lib/format"
import { useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { SourceIcon } from "@/components/bits"

const HOUR = 3_600_000
const LANES: Source[] = ["screen", "audio", "input"]
const AXIS_H = 18
const MATCH_H = 16
const LANE_H = 24
const REASON_H = 15

export interface TimelineProps {
  day: Date
  /** Every moment of the day, oldest first. */
  moments: Moment[]
  /** Lens overlay, keyed by moment id. Null when the lens is off. */
  lens: Map<number, LensMoment> | null
  /** The lens answered `deny`: everything is hidden. */
  lensDenied?: string | null
  agentName?: string
  /** Ids of moments that match the current search. Null when there is no search. */
  matchIds: Set<number> | null
  selectedId: number | null
  onSelect: (id: number | null) => void
  fit: boolean
  /** Capture is paused: the "now" marker turns amber. */
  paused?: boolean
  /** Choosing a time to forget: dragging marks a range (ms since epoch) instead of selecting moments. */
  rangeMode?: boolean
  range?: [number, number] | null
  onRange?: (r: [number, number] | null) => void
}

interface Run {
  lane: Source
  start: number
  end: number
  reason: string
  count: number
}

const ts = (m: Moment) => new Date(m.ts).getTime()

function nearest(list: Moment[], t: number): Moment | null {
  if (!list.length) return null
  let lo = 0
  let hi = list.length - 1
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (ts(list[mid]) < t) lo = mid + 1
    else hi = mid
  }
  const a = list[lo]
  const b = lo > 0 ? list[lo - 1] : null
  if (b && Math.abs(ts(b) - t) <= Math.abs(ts(a) - t)) return b
  return a
}

type Pct = (t: number) => number
type Hidden = (m: Moment) => string | null
const laneTopFor = (laneH: number) => (i: number) => AXIS_H + MATCH_H + i * laneH

/** Hour lines and labels. */
const HourGrid = memo(function HourGrid({ hours, pct }: { hours: number[]; pct: Pct }) {
  return (
    <>
      {hours.map((h, i) => {
        const p = pct(h)
        return (
          <div key={h} aria-hidden>
            <div className="absolute w-px bg-border" style={{ left: `${p}%`, top: AXIS_H - 2, bottom: 0 }} />
            <span
              className={cn(
                "absolute top-0 font-mono text-xs leading-[14px] text-muted-foreground tabular",
                i === 0 && p < 2 ? "" : p > 97 ? "-translate-x-full" : "-translate-x-1/2",
              )}
              style={{ left: `${p}%` }}
            >
              {fmtTime(h)}
            </span>
          </div>
        )
      })}
    </>
  )
})

/** Bands over moments the lens hides, with their reason when there is room. */
const RunsLayer = memo(function RunsLayer({ runs, pct, laneH, width }: { runs: Run[]; pct: Pct; laneH: number; width: number }) {
  const laneTop = laneTopFor(laneH)
  return (
    <>
      {runs.map((r) => {
        const i = LANES.indexOf(r.lane)
        const left = pct(r.start)
        const w = pct(r.end) - left
        const px = (w / 100) * width + 6
        return (
          <div key={`${r.lane}-${r.start}`} aria-hidden>
            <div
              className="hatch-strong absolute rounded-[3px] border border-dashed border-muted-foreground/60 bg-muted/70"
              style={{ left: `calc(${left}% - 3px)`, width: `calc(${w}% + 6px)`, top: laneTop(i) + 3, height: LANE_H - 6 }}
              title={`${r.count} hidden · ${reasonLabel(r.reason)}`}
            />
            {px > 84 && (
              <span
                className="pointer-events-none absolute -translate-x-1/2 text-xs leading-[14px] whitespace-nowrap text-muted-foreground"
                style={{ left: `${left + w / 2}%`, top: laneTop(i) + LANE_H - 1 }}
              >
                {reasonLabel(r.reason)}
              </span>
            )}
          </div>
        )
      })}
    </>
  )
})

/** One tick per moment: up to a few thousand nodes, so it redraws only when the moments, the lens or the axis change. */
const TickLayer = memo(function TickLayer({
  byLane,
  hiddenReason,
  pct,
  laneH,
}: {
  byLane: Record<Source, Moment[]>
  hiddenReason: Hidden
  pct: Pct
  laneH: number
}) {
  const laneTop = laneTopFor(laneH)
  return (
    <>
      {LANES.map((lane, i) =>
        byLane[lane].map((m) => {
          const hidden = hiddenReason(m)
          return (
            <div
              key={m.id}
              aria-hidden
              className={cn("absolute rounded-[1px]", hidden && "opacity-40")}
              style={{
                left: `${pct(ts(m))}%`,
                width: 2,
                marginLeft: -1,
                top: laneTop(i) + 5,
                height: LANE_H - 10,
                background: hidden ? "var(--muted-foreground)" : `var(--src-${lane})`,
              }}
            />
          )
        }),
      )}
    </>
  )
})

/** Diamonds above the lanes for moments that match the search. */
const MatchLayer = memo(function MatchLayer({
  moments,
  matchIds,
  hiddenReason,
  pct,
}: {
  moments: Moment[]
  matchIds: Set<number>
  hiddenReason: Hidden
  pct: Pct
}) {
  return (
    <>
      {moments
        .filter((m) => matchIds.has(m.id))
        .map((m) => {
          const hidden = !!hiddenReason(m)
          return (
            <span
              key={m.id}
              aria-hidden
              className={cn(
                "absolute size-[7px] rotate-45 rounded-[1px]",
                hidden ? "bg-card ring-1 ring-muted-foreground" : "bg-match ring-1 ring-foreground/60",
              )}
              style={{ left: `${pct(ts(m))}%`, top: AXIS_H + 4, marginLeft: -3.5 }}
            />
          )
        })}
    </>
  )
})

export const DayTimeline = memo(function DayTimeline({
  day,
  moments,
  lens,
  lensDenied,
  agentName,
  matchIds,
  selectedId,
  onSelect,
  fit,
  paused,
  rangeMode = false,
  range = null,
  onRange,
}: TimelineProps) {
  const now = useNow(30_000)
  const trackRef = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(800)
  const [hover, setHover] = useState<{ m: Moment; x: number } | null>(null)
  const [guideX, setGuideX] = useState<number | null>(null)
  const dragging = useRef(false)
  const rangeFrom = useRef<number | null>(null)

  useEffect(() => {
    const el = trackRef.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth || 800))
    ro.observe(el)
    setWidth(el.clientWidth || 800)
    return () => ro.disconnect()
  }, [])

  const dayStart = day.getTime()
  const dayEnd = addDays(day, 1).getTime()
  const isToday = now >= dayStart && now < dayEnd

  const [lo, hi] = useMemo(() => {
    if (!fit || !moments.length) return [dayStart, dayEnd]
    const first = ts(moments[0])
    const last = Math.max(ts(moments[moments.length - 1]), isToday ? now : 0)
    let a = Math.floor(first / HOUR) * HOUR
    let b = Math.ceil((last + 1) / HOUR) * HOUR
    if (b - a < 4 * HOUR) {
      const pad = (4 * HOUR - (b - a)) / 2
      a -= Math.ceil(pad / HOUR) * HOUR
      b += Math.ceil(pad / HOUR) * HOUR
    }
    return [Math.max(dayStart, a), Math.min(dayEnd, b)]
  }, [fit, moments, dayStart, dayEnd, isToday, now])

  const span = hi - lo
  const pct = useCallback((t: number) => ((t - lo) / span) * 100, [lo, span])

  const byLane = useMemo(() => {
    const out: Record<Source, Moment[]> = { screen: [], audio: [], input: [] }
    for (const m of moments) (out[m.source] ?? out.screen).push(m)
    return out
  }, [moments])

  const lensOn = !!lens || !!lensDenied
  const hiddenReason = useCallback(
    (m: Moment): string | null => {
      if (lensDenied) return lensDenied
      if (!lens) return null
      const l = lens.get(m.id)
      if (!l) return null
      return l.visible ? null : (l.reason ?? "hidden")
    },
    [lens, lensDenied],
  )

  const runs = useMemo(() => {
    if (!lensOn) return []
    // A long quiet stretch splits a run, so a band never claims time when nothing was captured.
    const maxGap = Math.max(15 * 60_000, (hi - lo) * 0.03)
    const out: Run[] = []
    for (const lane of LANES) {
      let cur: Run | null = null
      for (const m of byLane[lane]) {
        const r = hiddenReason(m)
        if (r && cur && cur.reason === r && ts(m) - cur.end <= maxGap) {
          cur.end = ts(m)
          cur.count++
        } else {
          if (cur) out.push(cur)
          cur = r ? { lane, start: ts(m), end: ts(m), reason: r, count: 1 } : null
        }
      }
      if (cur) out.push(cur)
    }
    return out
  }, [lensOn, byLane, hiddenReason, hi, lo])

  const laneH = LANE_H + (lensOn ? REASON_H : 0)
  const laneTop = laneTopFor(laneH)
  const trackH = AXIS_H + MATCH_H + LANES.length * laneH

  const hours = useMemo(() => {
    const step = span > 14 * HOUR ? 2 : 1
    const out: number[] = []
    for (let t = Math.ceil(lo / HOUR) * HOUR; t <= hi; t += step * HOUR) out.push(t)
    return out
  }, [lo, hi, span])

  const selected = useMemo(() => (selectedId !== null ? (moments.find((m) => m.id === selectedId) ?? null) : null), [moments, selectedId])

  const locate = (e: PointerEvent<HTMLDivElement>): { t: number; lane: Source | null; x: number } => {
    const rect = e.currentTarget.getBoundingClientRect()
    const x = Math.min(Math.max(e.clientX - rect.left, 0), rect.width)
    const y = e.clientY - rect.top
    const i = Math.floor((y - AXIS_H - MATCH_H) / laneH)
    const lane = i >= 0 && i < LANES.length ? LANES[i] : null
    return { t: lo + (x / rect.width) * span, lane, x }
  }

  const pick = (t: number, lane: Source | null, maxPx: number | null) => {
    const pool = lane && byLane[lane].length ? byLane[lane] : moments
    const m = nearest(pool, t)
    if (!m) return null
    if (maxPx !== null && (Math.abs(ts(m) - t) / span) * width > maxPx) return null
    return m
  }

  const second = (t: number) => Math.round(t / 1000) * 1000

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    e.currentTarget.setPointerCapture(e.pointerId)
    if (rangeMode) {
      const t = second(locate(e).t)
      rangeFrom.current = t
      onRange?.([t, t])
      return
    }
    dragging.current = true
    const { t, lane } = locate(e)
    const m = pick(t, lane, null)
    if (m) onSelect(m.id)
  }

  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const { t, lane, x } = locate(e)
    setGuideX(x)
    if (rangeMode) {
      if (rangeFrom.current !== null) {
        const a = rangeFrom.current
        const b = second(t)
        onRange?.(a <= b ? [a, b] : [b, a])
      }
      setHover(null)
      return
    }
    if (dragging.current) {
      const m = pick(t, null, null)
      if (m) onSelect(m.id)
      setHover(m ? { m, x: (pct(ts(m)) / 100) * width } : null)
      return
    }
    const m = pick(t, lane, 10)
    setHover(m ? { m, x: (pct(ts(m)) / 100) * width } : null)
  }

  const onPointerUp = () => {
    dragging.current = false
    rangeFrom.current = null
  }

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!moments.length) return
    const idx = selected ? moments.indexOf(selected) : -1
    let next: number | null = null
    if (e.key === "ArrowRight") next = Math.min(moments.length - 1, idx + 1)
    else if (e.key === "ArrowLeft") next = idx < 0 ? moments.length - 1 : Math.max(0, idx - 1)
    else if (e.key === "Home") next = 0
    else if (e.key === "End") next = moments.length - 1
    else if (e.key === "Escape") {
      onSelect(null)
      return
    }
    if (next !== null) {
      e.preventDefault()
      onSelect(moments[next].id)
    }
  }

  const hoverReason = hover ? hiddenReason(hover.m) : null

  return (
    <div className="flex select-none">
      {/* lane labels */}
      <div className="relative w-[78px] shrink-0" style={{ height: trackH }}>
        <span className="absolute left-0 text-xs text-muted-foreground" style={{ top: AXIS_H, lineHeight: `${MATCH_H}px` }}>
          {matchIds ? "Matches" : ""}
        </span>
        {LANES.map((lane, i) => (
          <div
            key={lane}
            className="absolute left-0 flex items-center gap-1.5 text-xs font-medium"
            style={{ top: laneTop(i), height: LANE_H }}
          >
            <SourceIcon source={lane} />
            {SOURCE_LABEL[lane]}
            <span className="font-normal text-muted-foreground tabular">{byLane[lane].length}</span>
          </div>
        ))}
      </div>

      {/* track */}
      <div
        ref={trackRef}
        role="slider"
        aria-label={
          rangeMode
            ? "Day timeline. Drag to mark the time to forget, or type the times below. The arrow keys move between moments."
            : "Day timeline. Use the arrow keys to move between moments."
        }
        aria-valuemin={lo}
        aria-valuemax={hi}
        aria-valuenow={selected ? ts(selected) : lo}
        aria-valuetext={selected ? `${fmtTime(selected.ts, true)} ${selected.app ?? selected.source}` : "No moment selected"}
        tabIndex={0}
        className={cn(
          "relative min-w-0 flex-1 rounded-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
          rangeMode ? "cursor-col-resize" : "cursor-crosshair",
        )}
        style={{ height: trackH }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerUp}
        onPointerLeave={() => {
          setHover(null)
          setGuideX(null)
        }}
        onKeyDown={onKeyDown}
      >
        <HourGrid hours={hours} pct={pct} />

        {/* the future, when looking at today */}
        {isToday && now < hi && (
          <div
            className="absolute right-0 bottom-0 opacity-60"
            style={{
              left: `${pct(Math.max(now, lo))}%`,
              top: AXIS_H + MATCH_H,
              backgroundImage: "radial-gradient(color-mix(in oklab, var(--foreground) 22%, transparent) 0.8px, transparent 1.1px)",
              backgroundSize: "6px 6px",
            }}
          />
        )}

        {/* lane baselines */}
        {LANES.map((lane, i) => (
          <div
            key={lane}
            className="absolute right-0 left-0 border-t border-dashed border-border"
            style={{ top: laneTop(i) + LANE_H / 2 }}
          />
        ))}

        <RunsLayer runs={runs} pct={pct} laneH={laneH} width={width} />
        <TickLayer byLane={byLane} hiddenReason={hiddenReason} pct={pct} laneH={laneH} />
        {matchIds && <MatchLayer moments={moments} matchIds={matchIds} hiddenReason={hiddenReason} pct={pct} />}

        {/* the time chosen to forget */}
        {range && range[1] >= lo && range[0] <= hi && (
          <div
            aria-hidden
            className="pointer-events-none absolute z-[5] border-x-2 border-bad-bd bg-bad-bg/70"
            style={{
              left: `${pct(Math.max(range[0], lo))}%`,
              width: `max(2px, ${pct(Math.min(range[1], hi)) - pct(Math.max(range[0], lo))}%)`,
              top: AXIS_H,
              bottom: 0,
            }}
          />
        )}

        {/* the selected moment, drawn over its tick */}
        {selected && (
          <div
            aria-hidden
            className={cn("absolute z-10 rounded-[1px]", hiddenReason(selected) && "opacity-60")}
            style={{
              left: `${pct(ts(selected))}%`,
              width: 3,
              marginLeft: -1.5,
              top: laneTop(Math.max(0, LANES.indexOf(selected.source))) + 2,
              height: LANE_H - 4,
              background: hiddenReason(selected) ? "var(--muted-foreground)" : `var(--src-${selected.source})`,
            }}
          />
        )}

        {/* now */}
        {isToday && now >= lo && now <= hi && (
          <>
            <div
              aria-hidden
              className={cn("absolute w-[1.5px]", paused ? "bg-warn-dot" : "bg-ok-dot")}
              style={{ left: `${pct(now)}%`, top: AXIS_H, bottom: 0 }}
            />
            <span
              aria-hidden
              className={cn(
                "absolute flex items-center gap-1 text-xs leading-[14px] font-semibold whitespace-nowrap",
                paused ? "text-warn-fg" : "text-ok-fg",
                pct(now) > 92 ? "-translate-x-full pr-1" : "pl-1",
              )}
              style={{ left: `${pct(now)}%`, top: AXIS_H + 1 }}
            >
              {paused ? "now · paused" : "now"}
            </span>
          </>
        )}

        {/* hover guide */}
        {guideX !== null && !dragging.current && (
          <div aria-hidden className="pointer-events-none absolute w-px bg-foreground/25" style={{ left: guideX, top: AXIS_H, bottom: 0 }} />
        )}

        {/* playhead */}
        {selected && (
          <>
            <div
              aria-hidden
              className="pointer-events-none absolute z-20 w-[1.5px] bg-foreground"
              style={{ left: `${pct(ts(selected))}%`, top: AXIS_H - 2, bottom: 0, marginLeft: -0.75 }}
            />
            <span
              aria-hidden
              className="pointer-events-none absolute top-0 z-20 -translate-x-1/2 rounded bg-foreground px-1 font-mono text-xs leading-4 text-background tabular"
              style={{ left: `${pct(ts(selected))}%` }}
            >
              {fmtTime(selected.ts, true)}
            </span>
          </>
        )}

        {/* hover preview */}
        {hover && (
          <div
            aria-hidden
            className="pointer-events-none absolute z-30 w-[280px] rounded-lg border bg-popover p-2.5 text-popover-foreground shadow-lg"
            style={{ left: Math.min(Math.max(hover.x - 140, -70), width - 210), top: trackH + 6 }}
          >
            <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <SourceIcon source={hover.m.source} />
              <span className="font-mono text-foreground tabular">{fmtTime(hover.m.ts, true)}</span>
              <span className="truncate">
                · {hover.m.source === "audio" ? (hover.m.speaker ?? "Audio") : (hover.m.app ?? SOURCE_LABEL[hover.m.source])}
                {hover.m.domain ? ` · ${hover.m.domain}` : ""}
              </span>
            </div>
            {hover.m.window && <p className="mt-0.5 truncate text-xs font-medium">{hover.m.window}</p>}
            <p className="mt-1 line-clamp-3 text-xs leading-snug">{hover.m.text || <i className="text-muted-foreground">No text</i>}</p>
            {lensOn && (
              <p className={cn("mt-1.5 text-xs font-medium", hoverReason ? "text-muted-foreground" : "text-ok-fg")}>
                {hoverReason ? `Hidden from ${agentName ?? "agent"} · ${reasonLabel(hoverReason)}` : `Visible to ${agentName ?? "agent"}`}
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  )
})
