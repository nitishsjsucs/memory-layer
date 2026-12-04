import { ArrowRight, CalendarDays, Repeat, Star } from "lucide-react"
import { api, type DaySession, type Star as StarT } from "@/lib/api"
import { useAction } from "@/lib/app-data"
import { addDays, fmtDay, fmtTime, startOfDay } from "@/lib/format"
import { navigate, useAsync, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { EmptyState, Pill } from "@/components/bits"

/** Local YYYY-MM-DD for a date. */
export const ymd = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`

export function WorkflowDayPanel({ catalogRevision }: { catalogRevision: number }) {
  const { query } = useRoute()
  const days = Array.from({ length: 5 }, (_, i) => ymd(addDays(startOfDay(new Date()), -i)))
  const day = query.get("day") ?? days[1]
  const v = useAsync(() => api.workflowDay(day), [day, catalogRevision])
  const sessions = v.data?.sessions ?? null
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5">
        {days.map((d) => (
          <button
            key={d}
            onClick={() => navigate("/workflows", { tab: "day", day: d })}
            className={cn(
              "rounded-full border px-3 py-1 text-[12px]",
              d === day ? "border-sky-500/60 bg-sky-500/10 font-medium" : "bg-card text-muted-foreground hover:text-foreground",
            )}
          >
            {fmtDay(new Date(`${d}T12:00:00`))}
          </button>
        ))}
        <span className="ml-2 text-[12px] text-muted-foreground">
          Star a session to show the workflow agents a good example of how you work.
        </span>
      </div>
      {sessions === null ? null : sessions.length === 0 ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState icon={CalendarDays} title="Nothing on this day">
            No screen or input moments were captured.
          </EmptyState>
        </div>
      ) : (
        <ol data-tour="day-sessions" className="space-y-2">
          {sessions.map((s) => (
            <SessionRow key={s.start} s={s} star={v.data!.stars.find((x) => x.start === s.start)} reload={v.reload} />
          ))}
        </ol>
      )}
    </div>
  )
}

function SessionRow({ s, star, reload }: { s: DaySession; star?: StarT; reload: () => void }) {
  const act = useAction()
  const toggle = async () => {
    await act<unknown>(() => (star ? api.unstarSession(star.id) : api.starSession(s.start, s.end === s.start ? addSecond(s.end) : s.end)))
    reload()
  }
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
              onClick={() => navigate("/workflows", { wf: s.workflow_id })}
              className="inline-flex items-center gap-1 rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[12px] font-medium"
            >
              <Repeat className="size-3" /> {s.workflow} <ArrowRight className="size-3" />
            </button>
          ) : (
            <span className="text-[12px] text-muted-foreground">Not part of a mapped workflow</span>
          )}
          {s.apps.map((a) => (
            <Pill key={a}>{a}</Pill>
          ))}
          <span className="text-[11px] text-muted-foreground">
            {s.moments} moment{s.moments === 1 ? "" : "s"}
          </span>
        </div>
        <p className="truncate text-[12.5px]">
          <span className="text-muted-foreground">{s.first.window}:</span> {s.first.text}
        </p>
      </div>
      <button
        onClick={toggle}
        title={star ? "Unstar" : "Star as a good example"}
        className={cn("self-start rounded-md p-1 hover:bg-accent", star ? "text-amber-500" : "text-muted-foreground/60")}
      >
        <Star className={cn("size-4", star && "fill-current")} />
      </button>
    </li>
  )
}

function addSecond(iso: string) {
  return new Date(new Date(iso).getTime() + 1000).toISOString()
}
