import { useEffect, useMemo, useRef, useState } from "react"
import { Check, ChevronDown, Clock, Eye, Info, Loader2, Search, X } from "lucide-react"
import { api, isLensVisible, type Consent, type ConsentDuration, type LensItem } from "@/lib/api"
import { runAction } from "@/lib/app-data"
import { fmtAgo, fmtIn, fmtTime, fmtWhen, purposeLabel } from "@/lib/format"
import { useAsync, useDebounced, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { AgentAvatar, ReasonChip } from "./bits"
import { StaleNote } from "./states"

const DURATIONS: { d: ConsentDuration; label: string }[] = [
  { d: "once", label: "Allow once" },
  { d: "1h", label: "1 hour" },
  { d: "today", label: "Today" },
]

/** A pending consent request. Used in the popover (compact), on an agent's page and in the requests list. */
export function ConsentCard({ consent, compact = false, highlight = false }: { consent: Consent; compact?: boolean; highlight?: boolean }) {
  const now = useNow(5_000)
  const [busy, setBusy] = useState<string | null>(null)
  const [preview, setPreview] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  // A link pointed here (Home, a receipt): bring the request into view once.
  useEffect(() => {
    if (highlight) ref.current?.scrollIntoView({ block: "center" })
  }, [highlight])

  const decide = async (key: string, fn: () => Promise<unknown>, msg: string) => {
    setBusy(key)
    await runAction(fn, msg)
    setBusy(null)
  }

  return (
    <div
      ref={ref}
      aria-current={highlight ? "true" : undefined}
      className={cn("rounded-lg border border-warn-bd bg-card shadow-xs", highlight && "ring-2 ring-sky-500/70")}
    >
      <div className={cn("flex gap-2.5", compact ? "p-3" : "p-4")}>
        <AgentAvatar name={consent.agent_name} />
        <div className="min-w-0 flex-1">
          <p className="text-[13px] leading-snug">
            <b className="font-semibold">{consent.agent_name}</b> wants your memory for{" "}
            <b className="font-semibold">{purposeLabel(consent.purpose)}</b>
          </p>
          <p className="text-xs text-muted-foreground">{consent.purpose_description}</p>
          {consent.reason && (
            <p className="mt-1 text-xs leading-snug">
              <span className="text-muted-foreground">It says: </span>
              <q className="italic">{consent.reason}</q>
            </p>
          )}
          <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <Clock className="size-3" aria-hidden /> asked {fmtAgo(consent.requested_at, now)}
              {consent.requests > 1 && ` · ${consent.requests} tries`}
            </span>
            {consent.request_expires_at && (
              <span className="text-warn-fg">request expires {fmtIn(consent.request_expires_at, now)}</span>
            )}
          </p>
        </div>
      </div>

      <ul className={cn("space-y-1 border-t bg-muted/30", compact ? "px-3 py-2" : "px-4 py-3")}>
        {consent.scope.map((line) => (
          <li key={line} className="flex items-start gap-2 text-xs leading-snug">
            <Check className="mt-0.5 size-3 shrink-0 text-muted-foreground" />
            <span>{line}</span>
          </li>
        ))}
      </ul>

      <div className={cn("border-t", compact ? "px-3 py-2" : "px-4 py-2.5")}>
        <button
          type="button"
          onClick={() => setPreview((v) => !v)}
          className="flex w-full items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground"
          aria-expanded={preview}
        >
          <Eye className="size-3.5" aria-hidden />
          Preview what it would see
          <ChevronDown className={cn("ml-auto size-3.5 transition-transform", preview && "rotate-180")} />
        </button>
        {preview && <ConsentPreview consent={consent} compact={compact} />}
      </div>

      <div className={cn("flex flex-wrap items-center gap-1.5 border-t", compact ? "px-3 py-2.5" : "px-4 py-3")}>
        {DURATIONS.map(({ d, label }) => (
          <Button
            key={d}
            size={compact ? "xs" : "sm"}
            variant={d === "once" ? "default" : "outline"}
            disabled={!!busy}
            onClick={() =>
              decide(d, () => api.approveConsent(consent.id, d), `${consent.agent_name}: allowed ${label === "Allow once" ? "once" : `for ${label.toLowerCase()}`}`)
            }
          >
            {busy === d && <Loader2 className="animate-spin" />}
            {label}
          </Button>
        ))}
        <Button
          size={compact ? "xs" : "sm"}
          variant="ghost"
          className="ml-auto text-bad-fg hover:bg-bad-bg hover:text-bad-fg"
          disabled={!!busy}
          onClick={() => decide("deny", () => api.denyConsent(consent.id), `${consent.agent_name}: denied for the next hour`)}
        >
          {busy === "deny" ? <Loader2 className="animate-spin" /> : <X />}
          Deny
        </Button>
      </div>
    </div>
  )
}

function ConsentPreview({ consent, compact }: { consent: Consent; compact: boolean }) {
  const [q, setQ] = useState("")
  const dq = useDebounced(q.trim(), 300)
  const lens = useAsync(() => api.previewConsent(consent.id, dq || undefined), [consent.id, dq], {
    refreshOn: ["ingest", "forget", "policy"],
  })
  const r = lens.data

  // Join visible moment ids with the owner's own search so we can say where they come from.
  const scopeFrom = r && isLensVisible(r) ? r.scope.from : null
  const scopeTo = r && isLensVisible(r) ? r.scope.to : null
  const pool = useAsync(
    () => api.search({ from: scopeFrom ?? undefined, to: scopeTo ?? undefined, limit: 500 }),
    [scopeFrom, scopeTo],
    { enabled: !!scopeFrom },
  )
  const sourcesSummary = useMemo(() => {
    if (!r || !isLensVisible(r) || !pool.data) return []
    const byId = new Map(pool.data.results.map((m) => [m.id, m]))
    const counts = new Map<string, number>()
    for (const lm of r.moments) {
      if (!lm.visible) continue
      const m = byId.get(lm.id)
      if (!m) continue
      const key = m.source === "audio" ? "Audio" : m.domain ? `${m.app ?? "?"} · ${m.domain}` : (m.app ?? m.source)
      counts.set(key, (counts.get(key) ?? 0) + 1)
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, compact ? 4 : 6)
  }, [r, pool.data, compact])

  if (lens.error && !r) return <p role="alert" className="mt-2 text-xs text-bad-fg">Preview failed: {lens.error.message}</p>
  if (!r) return <PreviewSkeleton />
  if (!isLensVisible(r)) return <p className="mt-2 text-xs text-muted-foreground">{r.message}</p>

  const total = r.counts.visible + r.counts.hidden
  return (
    <div className="mt-2 space-y-2">
      <p className="text-xs">
        If you approve, {consent.agent_name} could draw on <b className="tabular">{r.counts.visible}</b> of{" "}
        <span className="tabular">{total}</span> moments in its window ({fmtWhen(r.scope.from)} to now).
      </p>
      {sourcesSummary.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {sourcesSummary.map(([k, n]) => (
            <span key={k} className="inline-flex h-5 items-center gap-1 rounded-full border bg-background px-2 text-xs">
              {k} <b className="font-semibold tabular">{n}</b>
            </span>
          ))}
        </div>
      )}
      {r.counts.hidden > 0 && (
        <div className="flex flex-wrap gap-1">
          {Object.entries(r.counts.hidden_by_reason).map(([k, n]) => (
            <ReasonChip key={k} reason={k} count={n} />
          ))}
        </div>
      )}
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" />
        <Input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Try a question it might ask…"
          aria-label={`Try a question ${consent.agent_name} might ask`}
          className="h-7 pl-7 text-xs"
        />
      </div>
      <StaleNote state={lens} />
      {dq ? (
        <PreviewItems items={r.items} note={r.note} loading={lens.stale} />
      ) : (
        <p className="text-xs text-muted-foreground">Type a search to see the exact snippets it would receive.</p>
      )}
    </div>
  )
}

export function PreviewItems({ items, note, loading }: { items: LensItem[]; note: string | null; loading?: boolean }) {
  return (
    <div className={cn("space-y-1.5", loading && "opacity-60")} aria-busy={loading || undefined}>
      {items.length === 0 && <p className="text-xs text-muted-foreground">Nothing would be released for this search.</p>}
      {items.map((it, i) => (
        <LensItemCard key={i} item={it} />
      ))}
      {note && (
        <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
          <Info className="mt-px size-3 shrink-0" aria-hidden />
          <span>“{note}”</span>
        </p>
      )}
    </div>
  )
}

export function LensItemCard({ item }: { item: LensItem }) {
  const { time, text, ...rest } = item
  const meta = Object.entries(rest).filter(([, v]) => v !== null && v !== undefined && v !== "")
  return (
    <div className="rounded-md border bg-background px-2.5 py-1.5">
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        {time && <span className="font-mono tabular">{fmtTime(String(time))}</span>}
        {meta.map(([k, v]) => (
          <span key={k} className="truncate">
            {String(v)}
          </span>
        ))}
      </div>
      {text !== undefined && <p className="mt-0.5 font-mono text-xs leading-snug break-words">{String(text ?? "")}</p>}
    </div>
  )
}

function PreviewSkeleton() {
  return (
    <div role="status" aria-label="Loading the preview" className="mt-2 space-y-1.5">
      <div className="h-3 w-3/4 animate-pulse rounded bg-muted" />
      <div className="h-3 w-1/2 animate-pulse rounded bg-muted" />
    </div>
  )
}

