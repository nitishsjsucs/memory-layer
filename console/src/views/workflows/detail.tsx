// One workflow: its map, what the owner told the agents, reuse, history, and what an outside agent can get.
import type { ReactNode } from "react"
import { ShieldCheck } from "lucide-react"
import { api } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { ErrorBlock, LoadingBlock, StaleNote } from "@/components/states"
import { Header } from "./header"
import { Insights, TimingCard } from "./insights"
import { Questions } from "./questions"
import { Reuse } from "./reuse"
import { StepsCard } from "./steps"
import { VersionHistory } from "./history"

/** The catalog changed (an edit, a restore, a correction): the list and this panel refetch together. */
const catalogChanged = () => invalidate("catalog")

export function WorkflowDetailPanel({ id }: { id: string }) {
  const { online } = useConnection()
  const d = useAsync(() => api.workflow(id), [id], { enabled: online, refreshOn: ["catalog", "forget"] })
  if (!d.data) {
    return (
      <div className="rounded-xl border bg-card">
        {d.error ? <ErrorBlock title="Couldn't load this workflow" error={d.error} onRetry={d.reload} /> : <LoadingBlock label="Loading the workflow…" />}
      </div>
    )
  }
  const w = d.data.workflow
  return (
    <article aria-label={w.title} className="min-w-0 space-y-4">
      {d.stale && <StaleNote state={d} />}
      <Header w={w} onChanged={catalogChanged} />
      <StepsCard w={w} />
      {w.timing && <TimingCard timing={w.timing} />}
      <Insights w={w} />
      <Questions w={w} onChanged={catalogChanged} />
      <Reuse d={d.data} onChanged={d.reload} />
      <VersionHistory d={d.data} onChanged={catalogChanged} />
      <section data-tour="workflow-agent" aria-labelledby="wf-release" className="flex gap-3 rounded-xl border border-sky-500/30 bg-sky-500/5 p-4">
        <ShieldCheck className="mt-0.5 size-5 shrink-0 text-sky-600 dark:text-sky-400" aria-hidden />
        <div className="space-y-1 text-[12.5px]">
          <p id="wf-release" className="font-semibold">
            What an agent can get
          </p>
          <p className="text-muted-foreground">
            An agent with the <b className="text-foreground">workflow mapping</b> purpose calls <Code>find_workflows</Code> and{" "}
            <Code>get_workflow</Code>. It gets this workflow only through its own access: in full if every moment it cites is inside that
            access, only the steps it could have read itself otherwise (without the title, written from moments it may not see), or
            nothing. Archived workflows are never released. Every answer is masked and receipted.
          </p>
        </div>
      </section>
    </article>
  )
}

function Code({ children }: { children: ReactNode }) {
  return <code className="font-mono text-xs text-foreground">{children}</code>
}
