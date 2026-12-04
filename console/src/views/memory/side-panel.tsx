import { Check, Info, MousePointerClick, ShieldOff } from "lucide-react"
import { isLensVisible, type ApiError, type HiddenReason, type LensResult, type Moment, type Source } from "@/lib/api"
import { fmtTime, fmtWhen, grantLabel, purposeLabel, reasonLabel, SOURCE_LABEL } from "@/lib/format"
import { cn } from "@/lib/utils"
import { EmptyState, Field, Pill, SectionLabel, SourceDot, SourceIcon } from "@/components/bits"
import { LensItemCard } from "@/components/consent-card"
import { ErrorBlock, StaleNote, type StaleInput } from "@/components/states"
import { MomentFrame } from "@/components/frames/moment-frame"
import { Highlighted } from "./results-list"

export function LensPanel({
  result,
  agentName,
  purpose,
  q,
  state,
}: {
  result: LensResult | null
  agentName: string
  purpose: string
  q: string
  state: StaleInput & { error: ApiError | null }
}) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-2.5">
        <div className="min-w-0 flex-1">
          <p className="truncate text-[13px] font-semibold">See as {agentName}</p>
          <p className="truncate text-xs text-muted-foreground">{purposeLabel(purpose)}</p>
        </div>
        {result?.decision === "allow" && (
          <Pill tone="ok" dot title={grantLabel(result.grant_source)}>
            {result.grant_source?.startsWith("consent:") ? "Temporary grant" : "Standing grant"}
          </Pill>
        )}
        {result?.decision === "would_ask" && (
          <Pill tone="warn" dot>
            If you approve
          </Pill>
        )}
        {result?.decision === "deny" && (
          <Pill tone="bad" dot>
            No access
          </Pill>
        )}
      </div>

      <div
        className={cn("min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3 transition-opacity", state.stale && state.loading && "opacity-60")}
        aria-busy={state.loading || undefined}
      >
        <StaleNote state={state} />
        {state.error && !result && <ErrorBlock title="The lens could not be computed" error={state.error} onRetry={state.reload} className="py-6" />}
        {!result && !state.error && <div role="status" aria-label="Loading the lens" className="h-24 animate-pulse rounded-md bg-muted/70" />}

        {result && !isLensVisible(result) && (
          <div className="rounded-md border border-bad-bd bg-bad-bg p-3 text-xs text-bad-fg">
            <p className="flex items-center gap-1.5 font-medium">
              <ShieldOff className="size-3.5" aria-hidden /> {agentName} would be denied
            </p>
            <p className="mt-1">{result.message}</p>
          </div>
        )}

        {result && isLensVisible(result) && (
          <>
            {result.decision === "would_ask" && (
              <p className="rounded-md border border-warn-bd bg-warn-bg px-2.5 py-2 text-xs text-warn-fg">
                {agentName} has no grant for this purpose but can ask you. This preview uses the scope it would get if you approve.
              </p>
            )}

            <section className="space-y-1.5">
              <SectionLabel>Scope</SectionLabel>
              <ul className="space-y-1">
                {result.scope.lines.map((l) => (
                  <li key={l} className="flex items-start gap-2 text-xs leading-snug">
                    <Check className="mt-0.5 size-3 shrink-0 text-muted-foreground" aria-hidden />
                    {l}
                  </li>
                ))}
              </ul>
            </section>

            <section className="space-y-1.5">
              <SectionLabel right={result.decision === "would_ask" ? <span className="text-warn-fg">if you approve</span> : null}>
                What {agentName} would receive
              </SectionLabel>
              {!q ? (
                <p className="text-xs text-muted-foreground">
                  Search above to see the exact snippets {agentName} would get for that query: at most {result.scope.max_items} snippets,{" "}
                  {result.scope.max_chars.toLocaleString()} characters.
                </p>
              ) : (
                <div className="space-y-1.5">
                  {result.items.length === 0 && (
                    <p className="text-xs text-muted-foreground">Nothing. {agentName} would get no snippets for “{q}”.</p>
                  )}
                  {result.items.map((it, i) => (
                    <LensItemCard key={i} item={it} />
                  ))}
                  {result.note && (
                    <p className="flex items-start gap-1.5 rounded-md bg-muted/60 px-2 py-1.5 text-xs text-muted-foreground">
                      <Info className="mt-px size-3 shrink-0" aria-hidden />
                      <span>
                        Plus this note: <i>“{result.note}”</i>
                      </span>
                    </p>
                  )}
                </div>
              )}
            </section>

            <LensCounts result={result} />
          </>
        )}
      </div>
    </div>
  )
}

function LensCounts({ result }: { result: Extract<LensResult, { counts: unknown }> }) {
  const { visible, hidden, hidden_by_reason } = result.counts
  const total = visible + hidden
  const reasons = Object.entries(hidden_by_reason).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0)) as [HiddenReason, number][]
  return (
    <section className="space-y-2">
      <SectionLabel>On this day</SectionLabel>
      <div className="flex h-2 overflow-hidden rounded-full bg-muted" aria-hidden>
        <div className="h-full bg-allowed" style={{ width: total ? `${(visible / total) * 100}%` : 0 }} />
        <div className="hatch-strong h-full flex-1" />
      </div>
      <div className="flex justify-between text-xs">
        <span>
          <b className="tabular">{visible}</b> <span className="text-muted-foreground">visible</span>
        </span>
        <span>
          <b className="tabular">{hidden}</b> <span className="text-muted-foreground">hidden</span>
        </span>
      </div>
      {reasons.length > 0 && (
        <ul className="space-y-1">
          {reasons.map(([r, n]) => (
            <li key={r} className="flex items-center gap-2 text-xs">
              <span className="w-36 shrink-0 truncate">{reasonLabel(r)}</span>
              <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted" aria-hidden>
                <span className="hatch-strong block h-full bg-muted-foreground/30" style={{ width: `${(n / Math.max(hidden, 1)) * 100}%` }} />
              </span>
              <b className="w-6 text-right tabular">{n}</b>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function MomentPanel({
  moment,
  q,
  bySource,
  total,
}: {
  moment: Moment | null
  q: string
  bySource: Record<Source, number>
  total: number
}) {
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-2.5">
        <p className="flex-1 text-[13px] font-semibold">Moment</p>
        {moment && <span className="font-mono text-xs text-muted-foreground tabular">{fmtTime(moment.ts, true)}</span>}
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto px-4 py-3">
        {!moment ? (
          <EmptyState icon={MousePointerClick} title="Pick a moment" className="py-6">
            Click or drag on the timeline, or choose a result. Arrow keys step through the day.
          </EmptyState>
        ) : (
          <>
            <div className="flex items-center gap-2">
              <span className="grid size-8 place-items-center rounded-md border bg-muted">
                <SourceIcon source={moment.source} className="size-4" />
              </span>
              <div className="min-w-0">
                <p className="truncate text-[13px] font-semibold">
                  {moment.source === "audio" ? (moment.speaker ?? "Audio") : (moment.app ?? SOURCE_LABEL[moment.source])}
                </p>
                <p className="truncate text-xs text-muted-foreground">{moment.window ?? moment.domain ?? SOURCE_LABEL[moment.source]}</p>
              </div>
            </div>
            <MomentFrame moment={moment} />
            <div className="rounded-md border bg-muted/40 px-3 py-2 text-[12.5px] leading-relaxed break-words whitespace-pre-wrap">
              <Highlighted text={moment.text} q={q} />
            </div>
            <dl>
              <Field label="When">{fmtWhen(moment.ts)}</Field>
              <Field label="Source">{SOURCE_LABEL[moment.source]}</Field>
              {moment.app && <Field label="App">{moment.app}</Field>}
              {moment.window && <Field label="Window">{moment.window}</Field>}
              {moment.url && (
                <Field label="URL" mono>
                  {moment.url}
                </Field>
              )}
              {moment.speaker && <Field label="Speaker">{moment.speaker}</Field>}
              {moment.text_source && <Field label="Text from">{moment.text_source}</Field>}
              <Field label="Reference" mono>
                {moment.ref}
              </Field>
            </dl>
            <p className="text-xs text-muted-foreground">
              Shown as stored. Keys and card numbers were masked at ingest; excluded apps are never stored.
            </p>
          </>
        )}

        <section className="space-y-1.5 border-t pt-3">
          <SectionLabel>On this day</SectionLabel>
          <p className="text-xs">
            <b className="tabular">{total}</b> moments
          </p>
          <div className="flex flex-wrap gap-3 text-xs">
            {(Object.keys(bySource) as Source[]).map((s) => (
              <span key={s} className="inline-flex items-center gap-1.5">
                <SourceDot source={s} /> {SOURCE_LABEL[s]} <b className="tabular">{bySource[s]}</b>
              </span>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            Turn on <b>See as</b> to check what an agent could reach.
          </p>
        </section>
      </div>
    </div>
  )
}


/**
 * The selected moment, while seeing as an agent: whether this agent could reach it for this purpose, and if not, why.
 * A moment a search left out of the lens is said to be unchecked rather than guessed at.
 */
export function LensSelected({
  moment,
  lens,
  denied,
  checked,
  agentName,
}: {
  moment: Moment
  lens: { visible: boolean; reason: HiddenReason | null } | null
  denied: string | null
  checked: boolean
  agentName: string
}) {
  const where = moment.source === "audio" ? (moment.speaker ?? "Audio") : (moment.app ?? SOURCE_LABEL[moment.source])
  return (
    <section aria-label="Selected moment" className="shrink-0 space-y-1.5 border-b px-4 py-2.5">
      <div className="flex items-center gap-2 text-xs">
        <SourceIcon source={moment.source} />
        <span className="font-mono tabular">{fmtTime(moment.ts, true)}</span>
        <span className="min-w-0 flex-1 truncate font-medium">{where}</span>
        {!checked ? null : denied ? (
          <Pill tone="bad">Hidden</Pill>
        ) : lens ? (
          lens.visible ? (
            <Pill tone="ok" dot>
              Visible
            </Pill>
          ) : (
            <Pill tone="muted">Hidden</Pill>
          )
        ) : (
          <Pill tone="muted">Not checked</Pill>
        )}
      </div>
      <p className="line-clamp-2 text-xs leading-snug text-muted-foreground">{moment.text || "No text"}</p>
      <p className="text-xs">
        {!checked
          ? "Checking…"
          : denied
            ? `${agentName} would be denied this purpose, so it could reach nothing.`
            : lens
              ? lens.visible
                ? `${agentName} could reach this moment for this purpose: masked, and only as much as its budget allows.`
                : `Hidden from ${agentName}: ${reasonLabel(lens.reason ?? "hidden").toLowerCase()}.`
              : "Not part of this view's results (a search narrows it), so it was not checked."}
      </p>
    </section>
  )
}
