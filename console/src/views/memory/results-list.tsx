import { useEffect, useRef, useState } from "react"
import { Eye, SearchX } from "lucide-react"
import type { LensMoment, Moment } from "@/lib/api"
import { fmtTime, SOURCE_LABEL, splitHighlight } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { EmptyState, ReasonChip, SourceIcon } from "@/components/bits"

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

export function ResultsList({
  items,
  q,
  lens,
  lensDenied,
  agentName,
  selectedId,
  onSelect,
  loading,
  emptyText,
}: {
  items: Moment[]
  q: string
  lens: Map<number, LensMoment> | null
  lensDenied?: string | null
  agentName?: string
  selectedId: number | null
  onSelect: (id: number) => void
  loading: boolean
  emptyText: string
}) {
  const [shown, setShown] = useState(PAGE)
  const refs = useRef(new Map<number, HTMLButtonElement>())

  useEffect(() => setShown(PAGE), [items])

  useEffect(() => {
    if (selectedId === null) return
    const idx = items.findIndex((m) => m.id === selectedId)
    if (idx >= shown) setShown(idx + 50)
    refs.current.get(selectedId)?.scrollIntoView({ block: "nearest" })
  }, [selectedId, items, shown])

  if (!items.length) {
    return loading ? (
      <div className="space-y-2 p-3">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-10 animate-pulse rounded-md bg-muted/70" />
        ))}
      </div>
    ) : (
      <EmptyState icon={SearchX} title={emptyText} />
    )
  }

  const lensOn = !!lens || !!lensDenied
  return (
    <div className={cn("divide-y", loading && "opacity-70 transition-opacity")}>
      {items.slice(0, shown).map((m) => {
        const l = lens?.get(m.id)
        const reason = lensDenied ?? (l && !l.visible ? (l.reason ?? "hidden") : null)
        const sel = m.id === selectedId
        return (
          <button
            key={m.id}
            ref={(el) => {
              if (el) refs.current.set(m.id, el)
              else refs.current.delete(m.id)
            }}
            type="button"
            onClick={() => onSelect(m.id)}
            className={cn(
              "relative grid w-full grid-cols-[52px_16px_1fr_auto] items-start gap-x-2 px-3 py-2 text-left transition-colors hover:bg-accent/60",
              reason && "hatch bg-muted/40",
              sel && "bg-accent hover:bg-accent",
            )}
          >
            {sel && <span className="absolute inset-y-0 left-0 w-0.5 bg-foreground" />}
            <span className="pt-px font-mono text-[11.5px] text-muted-foreground tabular">{fmtTime(m.ts)}</span>
            <SourceIcon source={m.source} className={cn("mt-0.5", reason && "opacity-50")} />
            <span className="min-w-0">
              <span className={cn("block truncate text-xs font-medium", reason && "text-muted-foreground")}>{momentTitle(m)}</span>
              <span
                className={cn(
                  "line-clamp-2 text-[12.5px] leading-snug break-words",
                  reason ? "text-muted-foreground" : "text-foreground/90",
                  m.source === "screen" && /Terminal|iTerm|Code|Cursor/.test(m.app ?? "") && "font-mono text-[11.5px]",
                )}
              >
                <Highlighted text={m.text} q={q} />
              </span>
            </span>
            <span className="flex items-center pt-0.5">
              {reason ? (
                <ReasonChip reason={reason} />
              ) : lensOn ? (
                <span className="inline-flex items-center gap-1 text-[11px] font-medium text-ok-fg" title={`Visible to ${agentName ?? "agent"}`}>
                  <Eye className="size-3" /> Visible
                </span>
              ) : null}
            </span>
          </button>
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
}
