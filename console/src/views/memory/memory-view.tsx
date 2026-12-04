import { useMemo, useState } from "react"
import { ChevronLeft, ChevronRight, Loader2, Search, X } from "lucide-react"
import { api, isLensVisible, searchAll, type LensMoment, type Moment, type Source } from "@/lib/api"
import { useAppData } from "@/lib/app-data"
import { addDays, fmtDay, isSameDay, SOURCE_LABEL, startOfDay } from "@/lib/format"
import { navigate, useAsync, useDebounced, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { SourceDot } from "@/components/bits"
import { DayTimeline } from "./timeline"
import { ResultsList } from "./results-list"
import { LensBar, SeeAsPicker, type LensChoice } from "./see-as"
import { LensPanel, MomentPanel } from "./side-panel"

const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "Z")

function dayKey(d: Date): string {
  const p = (n: number) => String(n).padStart(2, "0")
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function parseDay(s: string | null): Date | null {
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return null
  const [y, m, d] = s.split("-").map(Number)
  const x = new Date(y, m - 1, d)
  return Number.isNaN(x.getTime()) ? null : x
}

export function MemoryView() {
  const route = useRoute()
  const { status, error, agents, policy, agentName } = useAppData()
  const online = !!status && !error

  const today = startOfDay(new Date())
  const day = parseDay(route.query.get("day")) ?? today
  const isToday = isSameDay(day, today)
  const lensChoice: LensChoice | null =
    route.query.get("agent") && route.query.get("purpose")
      ? { agent: route.query.get("agent")!, purpose: route.query.get("purpose")! }
      : null

  const setRoute = (next: { day?: Date; lens?: LensChoice | null }) => {
    const d = next.day ?? day
    const l = next.lens === undefined ? lensChoice : next.lens
    navigate("/", { day: isSameDay(d, today) ? null : dayKey(d), agent: l?.agent, purpose: l?.purpose })
  }

  const routeQ = route.query.get("q") ?? ""
  const [q, setQ] = useState(routeQ)
  const [lastRouteQ, setLastRouteQ] = useState(routeQ)
  if (routeQ !== lastRouteQ) {
    // the URL's q changed (the guided demo, or a shared link): adopt it
    setLastRouteQ(routeQ)
    setQ(routeQ)
  }
  const dq = useDebounced(q.trim(), 250)
  const [source, setSource] = useState<Source | "all">("all")
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [fit, setFit] = useState(true)

  const from = iso(day)
  const to = iso(addDays(day, 1))
  // Refetch today's data whenever memoryd reports a new ingest.
  const ingestKey = isToday ? status?.index.last_ingest : null

  const dayData = useAsync(() => searchAll({ from, to }), [from, to, ingestKey], { enabled: online })
  const matchData = useAsync(
    () => api.search({ q: dq, from, to, source: source === "all" ? undefined : source, limit: 200 }),
    [dq, from, to, source, ingestKey],
    { enabled: online && !!dq },
  )
  const lensData = useAsync(
    () => api.lens({ agent: lensChoice!.agent, purpose: lensChoice!.purpose, q: dq || null, time_range: null, from, to }),
    [lensChoice?.agent, lensChoice?.purpose, dq, from, to, ingestKey],
    { enabled: online && !!lensChoice },
  )

  const momentsAsc = useMemo(() => {
    const list = dayData.data?.results ?? []
    return [...list].sort((a, b) => (a.ts < b.ts ? -1 : a.ts > b.ts ? 1 : a.id - b.id))
  }, [dayData.data])

  // Data from an earlier day/query can linger while the next request is in flight; only use it when it fits.
  const lensResult = lensChoice ? lensData.data : null
  const lensMap = useMemo(() => {
    if (!lensResult || !isLensVisible(lensResult)) return null
    return new Map<number, LensMoment>(lensResult.moments.map((m) => [m.id, m]))
  }, [lensResult])
  const lensDenied = lensResult && !isLensVisible(lensResult) ? lensResult.reason : null

  const matches = dq ? (matchData.data?.results ?? null) : null
  const matchIds = useMemo(() => (matches ? new Set(matches.map((m) => m.id)) : null), [matches])

  const listItems: Moment[] = useMemo(() => {
    if (matches) return matches
    const list = dayData.data?.results ?? []
    return source === "all" ? list : list.filter((m) => m.source === source)
  }, [matches, dayData.data, source])

  const selected = useMemo(
    () => (selectedId === null ? null : (momentsAsc.find((m) => m.id === selectedId) ?? listItems.find((m) => m.id === selectedId) ?? null)),
    [selectedId, momentsAsc, listItems],
  )

  const bySource = useMemo(() => {
    const out: Record<Source, number> = { screen: 0, audio: 0, input: 0 }
    for (const m of momentsAsc) out[m.source] = (out[m.source] ?? 0) + 1
    return out
  }, [momentsAsc])

  const firstDay = status?.index.first ? startOfDay(new Date(status.index.first)) : null
  const canPrev = !firstDay || day.getTime() > firstDay.getTime()
  const lensAgentName = lensChoice ? agentName(lensChoice.agent) : undefined
  const loadingList = dq ? matchData.loading : dayData.loading
  const hiddenInList = lensMap ? listItems.filter((m) => lensMap.get(m.id)?.visible === false).length : 0

  return (
    <div className="flex h-full flex-col gap-2.5 overflow-hidden px-4 pt-3 pb-4">
      {/* toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <div className="relative min-w-[240px] flex-1">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && setQ("")}
            placeholder="Search your memory…"
            className="h-8 pr-24 pl-8"
            aria-label="Search your memory"
          />
          <span className="pointer-events-none absolute top-1/2 right-8 -translate-y-1/2 text-xs text-muted-foreground tabular">
            {dq && matchData.loading && <Loader2 className="inline size-3 animate-spin" />}
            {dq && matches && !matchData.loading && `${matchData.data?.total ?? 0} results`}
          </span>
          {q && (
            <button
              type="button"
              className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
              onClick={() => setQ("")}
              aria-label="Clear search"
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>

        <div className="flex items-center rounded-md border bg-background shadow-xs">
          <Button
            variant="ghost"
            size="icon-sm"
            className="rounded-r-none"
            disabled={!canPrev}
            onClick={() => {
              setSelectedId(null)
              setRoute({ day: addDays(day, -1) })
            }}
            aria-label="Previous day"
          >
            <ChevronLeft />
          </Button>
          <span className="min-w-[150px] px-2 text-center text-[13px] font-medium whitespace-nowrap">{fmtDay(day)}</span>
          <Button
            variant="ghost"
            size="icon-sm"
            className="rounded-l-none"
            disabled={isToday}
            onClick={() => {
              setSelectedId(null)
              setRoute({ day: addDays(day, 1) })
            }}
            aria-label="Next day"
          >
            <ChevronRight />
          </Button>
        </div>
        {!isToday && (
          <Button variant="outline" size="sm" onClick={() => setRoute({ day: today })}>
            Today
          </Button>
        )}

        <Select value={source} onValueChange={(v) => setSource(v as Source | "all")}>
          <SelectTrigger size="sm" className="w-[132px]" aria-label="Source">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All sources</SelectItem>
            {(["screen", "audio", "input"] as Source[]).map((s) => (
              <SelectItem key={s} value={s}>
                <SourceDot source={s} /> {SOURCE_LABEL[s]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <span data-tour="see-as">
          <SeeAsPicker agents={agents} policy={policy} value={lensChoice} onChange={(l) => setRoute({ lens: l })} />
        </span>
      </div>

      {lensChoice && (
        <LensBar
          agentName={lensAgentName ?? lensChoice.agent}
          purpose={lensChoice.purpose}
          result={lensResult ?? null}
          dayLabel={fmtDay(day)}
          onClose={() => setRoute({ lens: null })}
        />
      )}

      {/* timeline */}
      <div data-tour="timeline" className="shrink-0 rounded-xl border bg-card px-4 pt-2.5 pb-3 shadow-xs">
        <div className="mb-1.5 flex items-center gap-3">
          <p className="text-[13px] font-semibold">{isToday ? "Your day" : fmtDay(day)}</p>
          <span className="text-xs text-muted-foreground tabular">
            {dayData.data ? `${dayData.data.total} moments` : dayData.loading ? "loading…" : ""}
          </span>
          <div className="ml-auto flex items-center gap-3 text-[11px] text-muted-foreground">
            {(["screen", "audio", "input"] as Source[]).map((s) => (
              <span key={s} className="hidden items-center gap-1 sm:inline-flex">
                <span className="h-2.5 w-0.5 rounded-[1px]" style={{ background: `var(--src-${s})` }} />
                {SOURCE_LABEL[s]}
              </span>
            ))}
            {dq && (
              <span className="inline-flex items-center gap-1">
                <span className="size-[7px] rotate-45 rounded-[1px] bg-match ring-1 ring-foreground/60" /> Match
              </span>
            )}
            {lensChoice && (
              <span className="inline-flex items-center gap-1">
                <span className="hatch-strong h-2.5 w-4 rounded-[2px] border border-dashed border-muted-foreground/60" />
                Hidden from {lensAgentName}
              </span>
            )}
            <ToggleGroup
              type="single"
              size="sm"
              variant="outline"
              value={fit ? "fit" : "day"}
              onValueChange={(v) => v && setFit(v === "fit")}
            >
              <ToggleGroupItem value="fit" className="h-6 px-2 text-[11px]">
                Active hours
              </ToggleGroupItem>
              <ToggleGroupItem value="day" className="h-6 px-2 text-[11px]">
                24 h
              </ToggleGroupItem>
            </ToggleGroup>
          </div>
        </div>
        {dayData.error && !error ? (
          <p className="py-6 text-center text-xs text-bad-fg">Couldn't load this day: {dayData.error.message}</p>
        ) : momentsAsc.length === 0 && (!dayData.loading || !online) ? (
          <p className="py-8 text-center text-xs text-muted-foreground">
            {error
              ? "Waiting for memoryd…"
              : !online || !dayData.data
                ? "Loading…"
                : `Nothing was captured on ${fmtDay(day).replace("Today · ", "")}.`}
          </p>
        ) : (
          <DayTimeline
            day={day}
            moments={momentsAsc}
            lens={lensMap}
            lensDenied={lensDenied}
            agentName={lensAgentName}
            matchIds={matchIds}
            selectedId={selectedId}
            onSelect={setSelectedId}
            fit={fit}
            paused={!!status?.paused}
          />
        )}
      </div>

      {/* results + side panel */}
      <div className="flex min-h-0 flex-1 gap-3">
        <div data-tour="results" className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-xl border bg-card shadow-xs">
          <div className="flex h-9 shrink-0 items-center gap-2 border-b px-3 text-xs">
            <span className="font-medium">{dq ? `Results for “${dq}”` : "All moments"}</span>
            <span className="text-muted-foreground tabular">
              {listItems.length}
              {dq && matchData.data && matchData.data.total > listItems.length ? ` of ${matchData.data.total}` : ""}
              {source !== "all" ? ` · ${SOURCE_LABEL[source]} only` : ""}
            </span>
            {lensMap && (
              <span className="ml-auto text-muted-foreground tabular">
                {listItems.length - hiddenInList} visible · {hiddenInList} hidden from {lensAgentName}
              </span>
            )}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            <ResultsList
              items={listItems}
              q={dq}
              lens={lensMap}
              lensDenied={lensDenied}
              agentName={lensAgentName}
              selectedId={selectedId}
              onSelect={setSelectedId}
              loading={loadingList || (!online && !error) || (!dq && !dayData.data && !error)}
              emptyText={
                error
                  ? error.kind === "unreachable"
                    ? "memoryd is offline"
                    : "Not connected to memoryd"
                  : dq
                    ? `Nothing matched “${dq}” on this day`
                    : source !== "all"
                      ? `No ${SOURCE_LABEL[source].toLowerCase()} moments on this day`
                      : "No moments on this day"
              }
            />
          </div>
        </div>

        <aside data-tour="side-panel" className={cn("hidden w-[340px] shrink-0 overflow-hidden rounded-xl border bg-card shadow-xs lg:block")}>
          {lensChoice ? (
            <LensPanel
              result={lensResult ?? null}
              agentName={lensAgentName ?? lensChoice.agent}
              purpose={lensChoice.purpose}
              q={dq}
              loading={lensData.loading}
              error={lensData.error?.message ?? null}
            />
          ) : (
            <MomentPanel moment={selected} q={dq} bySource={bySource} total={momentsAsc.length} />
          )}
        </aside>
      </div>
    </div>
  )
}
