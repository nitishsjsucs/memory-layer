import { memo, useEffect, useRef, useState } from "react"
import { Eye, SearchX } from "lucide-react"
import type { LensMoment, Moment } from "@/lib/api"
import { fmtTime, reasonLabel, SOURCE_LABEL, splitHighlight } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { EmptyState, ReasonChip, SourceIcon } from "@/components/bits"
import { LoadingRows } from "@/components/states"

const PAGE = 300

export function Highlighted({ text, q }: { text: string; q: string }) {
  if (!q) return <>{text}</>
  return (
    <>
      {splitHighlight(text, q).map((p, i) => (p.hit ? <mark key={i}>{p.t}</mark> : <span key={i}>{p.t}</span>))}
    </>
  )
}

export function momentTitle(m: Moment): string {
  if (m.source === "audio") return m.speaker ? `${m.speaker}` : "Audio"
  const where = m.window ?? m.domain
  return [m.app ?? SOURCE_LABEL[m.source], where].filter(Boolean).join(" · ")
}

const CODE_APPS = /Terminal|iTerm|Code|Cursor/

/** One result. Memoised: it redraws only when its own moment, selection or lens verdict changes. */
const ResultRow = memo(function ResultRow({
  m,
  q,
  reason,
  lensOn,
  agentName,
  selected,
  onSelect,
}: {
  m: Moment
  q: string
  reason: string | null
  lensOn: boolean
  agentName?: string
  selected: boolean
  onSelect: (id: number) => void
}) {
  return (
    <button
      type="button"
      data-moment-id={m.id}
      onClick={() => onSelect(m.id)}
      aria-current={selected ? "true" : undefined}
      className={cn(
        "relative grid w-full grid-cols-[56px_16px_1fr_auto] items-start gap-x-2 px-3 py-2 text-left transition-colors hover:bg-accent/60",
        reason && "hatch bg-muted/40",
        selected && "bg-accent hover:bg-accent",
      )}
    >
      {selected && <span className="absolute inset-y-0 left-0 w-0.5 bg-foreground" aria-hidden />}
      <span className="pt-px font-mono text-xs text-muted-foreground tabular">{fmtTime(m.ts)}</span>
      <SourceIcon source={m.source} className={cn("mt-0.5", reason && "opacity-50")} />
      <span className="min-w-0">
        <span className={cn("block truncate text-xs font-medium", reason && "text-muted-foreground")}>{momentTitle(m)}</span>
        <span
          className={cn(
            "line-clamp-2 text-[12.5px] leading-snug break-words",
            reason ? "text-muted-foreground" : "text-foreground/90",
            m.source === "screen" && CODE_APPS.test(m.app ?? "") && "font-mono text-xs",
          )}
        >
          <Highlighted text={m.text} q={q} />
        </span>
      </span>
      <span className="flex items-center pt-0.5">
        {reason ? (
          <ReasonChip reason={reason} />
        ) : lensOn ? (
          <span className="inline-flex items-center gap-1 text-xs font-medium text-ok-fg" title={`Visible to ${agentName ?? "agent"}`}>
            <Eye className="size-3" aria-hidden /> Visible
          </span>
        ) : null}
      </span>
      {reason && <span className="sr-only">Hidden from {agentName ?? "the agent"}: {reasonLabel(reason)}</span>}
    </button>
  )
})

/**
 * The moments of the day, or the search results.
 * `state`: "loading" before anything for these inputs arrived; "stale" while newer results load over older ones.
 */
export const ResultsList = memo(function ResultsList({
  items,
  resetKey,
  q,
  lens,
  lensDenied,
  agentName,
  selectedId,
  onSelect,
  state,
  emptyText,
}: {
  items: Moment[]
  /** Paging starts over when this changes (a new day, query or source), not when new moments arrive. */
  resetKey: string
  q: string
  lens: Map<number, LensMoment> | null
  lensDenied?: string | null
  agentName?: string
  selectedId: number | null
  onSelect: (id: number) => void
  state: "loading" | "stale" | "ready"
  emptyText: string
}) {
  const [shown, setShown] = useState(PAGE)
  const [lastKey, setLastKey] = useState(resetKey)
  if (resetKey !== lastKey) {
    setLastKey(resetKey)
    setShown(PAGE)
  }
  const box = useRef<HTMLDivElement>(null)

  // Bring the selected moment into view when the selection changes (from the timeline or the keyboard), not when
  // new moments arrive. The row may only exist after paging further, so the scroll waits for it.
  const itemsRef = useRef(items)
  itemsRef.current = items
  const scrollTo = useRef<number | null>(null)
  useEffect(() => {
    if (selectedId === null) return
    const idx = itemsRef.current.findIndex((m) => m.id === selectedId)
    scrollTo.current = idx < 0 ? null : selectedId
    setShown((s) => (idx >= s ? idx + 50 : s))
  }, [selectedId])
  useEffect(() => {
    const id = scrollTo.current
    if (id === null) return
    const el = box.current?.querySelector(`[data-moment-id="${id}"]`)
    if (el) {
      el.scrollIntoView({ block: "nearest" })
      scrollTo.current = null
    }
  })

  if (!items.length) {
    return state === "loading" ? <LoadingRows rows={6} label="Loading moments" /> : <EmptyState icon={SearchX} title={emptyText} />
  }

  const lensOn = !!lens || !!lensDenied
  return (
    <div ref={box} className={cn("divide-y transition-opacity", state === "stale" && "opacity-60")} aria-busy={state === "stale" || undefined}>
      {items.slice(0, shown).map((m) => {
        const l = lens?.get(m.id)
        const reason = lensDenied ?? (l && !l.visible ? (l.reason ?? "hidden") : null)
        return (
          <ResultRow
            key={m.id}
            m={m}
            q={q}
            reason={reason}
            lensOn={lensOn}
            agentName={agentName}
            selected={m.id === selectedId}
            onSelect={onSelect}
          />
        )
      })}
      {items.length > shown && (
        <div className="p-3 text-center">
          <Button variant="outline" size="sm" onClick={() => setShown((s) => s + PAGE)}>
            Show {Math.min(PAGE, items.length - shown)} more of {items.length - shown}
          </Button>
        </div>
      )}
    </div>
  )
})
