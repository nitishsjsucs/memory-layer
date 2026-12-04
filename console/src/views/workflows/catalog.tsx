// The "Workflows" tab: the list of mapped workflows and the one selected.
import { memo, useMemo, useState } from "react"
import { ListChecks, Search, Workflow as WorkflowIcon } from "lucide-react"
import { api, type WorkflowAgentsStatus, type WorkflowSummary } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { fmtWhenDay } from "@/lib/format"
import { navigate, useAsync, useDebounced, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { EmptyState, Pill } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { WorkflowDetailPanel } from "./detail"
import { GRADE, minutes, plural, REVIEW } from "./labels"
import { markerLines, sharingText } from "./markers"
import { RunButton, runState } from "./run-button"

export function CatalogPanel({ agents }: { agents: WorkflowAgentsStatus | null }) {
  const { online } = useConnection()
  const { query } = useRoute()
  const [q, setQ] = useState("")
  const dq = useDebounced(q.trim(), 200)
  const archived = query.get("archived") === "1"
  const list = useAsync(() => api.workflows({ q: dq || undefined, archived }), [dq, archived], {
    enabled: online,
    refreshOn: ["catalog", "forget"],
  })
  const wfs = useMemo(() => list.data?.workflows ?? [], [list.data])
  const selected = wfs.find((w) => w.id === query.get("wf")) ?? wfs[0]
  const reviewing = query.get("review") === "1"
  // What review mode steps through: workflows not reviewed yet, in list order (archived ones are never shared, so skipped).
  const queue = useMemo(() => wfs.filter((w) => w.reviewStatus === "unreviewed" && !w.archived).map((w) => w.id), [wfs])

  if (!list.data) {
    return (
      <div className="rounded-xl border bg-card">
        {list.error ? (
          <ErrorBlock title="Workflows are not available" error={list.error} onRetry={list.reload} />
        ) : online ? (
          <LoadingRows rows={4} label="Loading workflows" />
        ) : (
          <EmptyState icon={WorkflowIcon} title="Waiting for memoryd" />
        )}
      </div>
    )
  }
  const empty = wfs.length === 0 && !dq && !archived && list.current
  return (
    <div className="space-y-3">
      <p data-tour="workflow-summary" className="flex flex-wrap items-center gap-x-1 text-[12.5px] text-muted-foreground">
        <b className="font-semibold text-foreground">
          {wfs.length} {archived ? "archived " : ""}
          {wfs.length === 1 ? "workflow" : "workflows"}
        </b>
        {list.data.checkedThrough ? <> · your memory checked through {fmtWhenDay(list.data.checkedThrough)}</> : <> · not mapped yet</>}
        {list.data.archivedCount > 0 && (
          <>
            {" · "}
            <button
              type="button"
              className="rounded-sm underline-offset-2 hover:underline"
              onClick={() => navigate("/workflows", { archived: archived ? null : "1" })}
            >
              {archived ? "show current" : `${list.data.archivedCount} archived`}
            </button>
          </>
        )}
        <StaleNote state={list} className="ml-2" />
        {queue.length > 0 && !reviewing && !archived && (
          <Button size="xs" className="ml-auto" onClick={() => navigate("/workflows", { wf: queue[0], review: "1" })}>
            <ListChecks /> Review {queue.length === 1 ? "the 1 not reviewed" : `${queue.length} not reviewed, one by one`}
          </Button>
        )}
      </p>
      {empty ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState
            icon={WorkflowIcon}
            title={agents?.running ? "The workflow agents are mapping your work…" : "No workflows yet"}
            action={agents && !agents.running ? <RunButton status={runState(agents)} startLabel="Map my work" /> : null}
          >
            {agents?.running ? (
              <>Drafts appear under Workflow agents as they are written; a workflow shows here once Review has checked every quote.</>
            ) : (
              <>
                Memory Layer's workflow agents read your memory through the same gate as any agent, draft the jobs you repeat, and publish
                only what memoryd can verify.
              </>
            )}
          </EmptyState>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 @3xl/main:grid-cols-[300px_1fr]">
          <div className="space-y-2 self-start">
            <div className="relative">
              <Search className="absolute top-2 left-2.5 size-3.5 text-muted-foreground" aria-hidden />
              <Input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Find a workflow"
                aria-label="Find a workflow"
                className="h-8 pl-8 text-[12.5px]"
              />
            </div>
            <ul data-tour="workflow-list" aria-label="Workflows" className={cn("space-y-2 transition-opacity", list.stale && list.loading && "opacity-60")}>
              {wfs.map((w) => (
                <li key={w.id}>
                  <WorkflowCard w={w} active={w.id === selected?.id} archived={archived} reviewing={reviewing} />
                </li>
              ))}
            </ul>
          </div>
          {selected ? (
            <WorkflowDetailPanel key={selected.id} id={selected.id} reviewing={reviewing} queue={queue} focus={query.get("focus")} />
          ) : (
            <div className="rounded-xl border border-dashed bg-card">
              <EmptyState
                icon={Search}
                title="Nothing matches"
                action={
                  q ? (
                    <Button size="sm" variant="outline" onClick={() => setQ("")}>
                      Clear the search
                    </Button>
                  ) : null
                }
              />
            </div>
          )}
        </div>
      )}
    </div>
  )
}

const WorkflowCard = memo(function WorkflowCard({
  w,
  active,
  archived,
  reviewing,
}: {
  w: WorkflowSummary
  active: boolean
  archived: boolean
  reviewing: boolean
}) {
  const sh = sharingText(w.sharing, w.reviewReset)
  const marks = markerLines(w)
  return (
    <button
      type="button"
      onClick={() => navigate("/workflows", { wf: w.id, archived: archived ? "1" : null, review: reviewing ? "1" : null })}
      aria-current={active ? "true" : undefined}
      className={cn(
        "w-full rounded-xl border bg-card p-3 text-left shadow-xs transition-colors hover:bg-accent/50",
        active && "border-sky-500/60 ring-1 ring-sky-500/40",
      )}
    >
      <span className="block text-[13.5px] leading-snug font-semibold">{w.title}</span>
      <span className="mt-1 block text-xs text-muted-foreground">
        {w.frequency}
        {w.averageMinutes != null && <> · {minutes(w.averageMinutes)}</>} · {plural(w.stageCount, "step")}
      </span>
      <span className="mt-2 flex flex-wrap gap-1">
        <Pill tone={GRADE[w.quality.grade].tone} dot>
          {GRADE[w.quality.grade].label}
        </Pill>
        {w.reviewStatus === "unreviewed" ? (
          <Pill tone="outline" className="border-sky-500/40 text-sky-700 dark:text-sky-300">
            New
          </Pill>
        ) : (
          <Pill tone={REVIEW[w.reviewStatus].tone}>{REVIEW[w.reviewStatus].label}</Pill>
        )}
        {sh && (
          <Pill tone={sh.shared ? "ok" : "muted"} title={sh.why}>
            {sh.shared ? "Shared" : "Not shared"}
          </Pill>
        )}
        {marks.length > 0 && (
          <Pill tone="warn" title={marks.join("\n")}>
            Evidence removed
          </Pill>
        )}
        {w.openQuestions > 0 && <Pill>{plural(w.openQuestions, "open question")}</Pill>}
        {w.userEdited && <Pill>Edited by you</Pill>}
      </span>
    </button>
  )
})
