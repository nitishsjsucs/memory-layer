// The "A day" tab: a day's work sessions, which workflow each belongs to, and stars for good examples.
import { memo } from "react"
import { ArrowRight, CalendarDays, Repeat, Star } from "lucide-react"
import { api, type DaySession, type Star as StarT } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { addDays, dayKey, fmtDay, fmtTime, parseDayKey, startOfDay } from "@/lib/format"
import { navigate, useAsync, useRoute } from "@/lib/hooks"
import type { Topic } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { EmptyState, Pill } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { plural } from "./labels"

const PAST: Topic[] = ["catalog", "forget"]
/** Today's sessions also grow as moments arrive. */
const TODAY: Topic[] = ["catalog", "forget", "ingest"]

export function WorkflowDayPanel() {
  const { online } = useConnection()
  const { query } = useRoute()
  const today = dayKey(new Date())
  const days = Array.from({ length: 5 }, (_, i) => dayKey(addDays(startOfDay(new Date()), -i)))
  const asked = query.get("day")
  const day = asked && parseDayKey(asked) ? asked : days[1]
  const v = useAsync(() => api.workflowDay(day), [day], { enabled: online, refreshOn: day === today ? TODAY : PAST })
  const sessions = v.data?.sessions ?? null
  const stars = v.data?.stars

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        <ToggleGroup
          type="single"
          size="sm"
          value={day}
          onValueChange={(d) => d && navigate("/workflows", { tab: "day", day: d })}
          aria-label="Day"
          spacing={1.5}
          className="flex-wrap"
        >
          {(days.includes(day) ? days : [...days, day]).map((d) => (
            <ToggleGroupItem
              key={d}
              value={d}
              className="h-7 rounded-full border px-3 text-xs data-[state=off]:bg-card data-[state=off]:text-muted-foreground data-[state=on]:border-sky-500/60 data-[state=on]:bg-sky-500/10 data-[state=on]:font-medium"
            >
              {fmtDay(parseDayKey(d)!)}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <span className="ml-2 text-xs text-muted-foreground">Star a session to show the workflow agents a good example of how you work.</span>
        <StaleNote state={v} className="ml-auto" />
      </div>
      {!v.data ? (
        <div className="rounded-xl border bg-card">
          {v.error ? (
            <ErrorBlock title="Couldn't load this day" error={v.error} onRetry={v.reload} />
          ) : online ? (
            <LoadingRows rows={4} label="Loading the day" />
          ) : (
            <EmptyState icon={CalendarDays} title="Waiting for memoryd" />
          )}
        </div>
      ) : sessions && sessions.length === 0 ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState
            icon={CalendarDays}
            title="Nothing on this day"
            action={
              <Button size="sm" variant="outline" onClick={() => navigate("/workflows", { tab: "day", day: dayKey(addDays(parseDayKey(day)!, -1)) })}>
                Show the day before
              </Button>
            }
          >
            No screen or input moments were captured.
          </EmptyState>
        </div>
      ) : (
        <ol
          data-tour="day-sessions"
          aria-label={`Work sessions, ${fmtDay(parseDayKey(day)!)}`}
          aria-busy={v.stale && v.loading ? true : undefined}
          className={cn("space-y-2 transition-opacity", v.stale && v.loading && "opacity-60")}
        >
          {(sessions ?? []).map((s) => (
            <SessionRow key={s.start} s={s} star={stars?.find((x) => x.start === s.start)} onChanged={v.reload} />
          ))}
        </ol>
      )}
    </div>
  )
}

const SessionRow = memo(function SessionRow({ s, star, onChanged }: { s: DaySession; star?: StarT; onChanged: () => void }) {
  const { online } = useConnection()
  const toggle = async () => {
    await runAction<unknown>(() => (star ? api.unstarSession(star.id) : api.starSession(s.start, s.end === s.start ? addSecond(s.end) : s.end)))
    onChanged()
  }
  const when = `${fmtTime(s.start)}, ${s.minutes ? `${s.minutes} min` : "a moment"}`
  return (
    <li className="grid grid-cols-[96px_1fr_auto] gap-3 rounded-xl border bg-card p-3 shadow-xs">
      <div className="text-[12.5px] tabular">
        <div className="font-semibold">{fmtTime(s.start)}</div>
        <div className="text-muted-foreground">{s.minutes ? `${s.minutes} min` : "a moment"}</div>
      </div>
      <div className="min-w-0 space-y-1">
        <div className="flex flex-wrap items-center gap-1.5">
          {s.workflow ? (
            <button
              type="button"
              onClick={() => navigate("/workflows", { wf: s.workflow_id })}
              className="inline-flex items-center gap-1 rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-xs font-medium"
            >
              <Repeat className="size-3" aria-hidden /> {s.workflow} <ArrowRight className="size-3" aria-hidden />
              <span className="sr-only">(open the workflow)</span>
            </button>
          ) : (
            <span className="text-xs text-muted-foreground">Not part of a mapped workflow</span>
          )}
          {s.apps.map((a) => (
            <Pill key={a}>{a}</Pill>
          ))}
          <span className="text-xs text-muted-foreground">{plural(s.moments, "moment")}</span>
        </div>
        <p className="truncate text-[12.5px]">
          <span className="text-muted-foreground">{s.first.window}:</span> {s.first.text}
        </p>
      </div>
      <button
        type="button"
        onClick={toggle}
        disabled={!online}
        aria-pressed={!!star}
        aria-label={`Star the session at ${when} as a good example`}
        title={star ? "Unstar" : "Star as a good example"}
        className={cn("self-start rounded-md p-1 hover:bg-accent disabled:opacity-50", star ? "text-amber-500" : "text-muted-foreground/60")}
      >
        <Star className={cn("size-4", star && "fill-current")} aria-hidden />
      </button>
    </li>
  )
})

function addSecond(iso: string) {
  return new Date(new Date(iso).getTime() + 1000).toISOString()
}
