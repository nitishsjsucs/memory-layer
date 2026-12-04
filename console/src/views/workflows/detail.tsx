// One workflow: its map, what the owner told the agents, reuse, history, and what an outside agent can get.
import { useEffect, type ReactNode } from "react"
import { ReceiptText, ShieldCheck } from "lucide-react"
import { api } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { href, useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { ErrorBlock, LoadingBlock, StaleNote } from "@/components/states"
import { Header } from "./header"
import { Insights, TimingCard } from "./insights"
import { Questions } from "./questions"
import { Reuse } from "./reuse"
import { StepsCard } from "./steps"
import { VersionHistory } from "./history"
import { ReviewBar } from "./review-bar"
import { InputsAndOutputs, VariablesProvider } from "./variables"

/** The catalog changed (an edit, a restore, a correction): the list and this panel refetch together. */
const catalogChanged = () => invalidate("catalog")

export function WorkflowDetailPanel({ id, reviewing, queue, focus }: { id: string; reviewing: boolean; queue: string[]; focus: string | null }) {
  const { online } = useConnection()
  const d = useAsync(() => api.workflow(id), [id], { enabled: online, refreshOn: ["catalog", "forget"] })
  const loaded = !!d.data
  // A link from Home's open questions lands on them.
  useEffect(() => {
    if (loaded && focus === "questions") document.getElementById("wf-tell")?.scrollIntoView({ block: "start" })
  }, [loaded, focus])
  if (!d.data) {
    return (
      <div className="rounded-xl border bg-card">
        {d.error ? <ErrorBlock title="Couldn't load this workflow" error={d.error} onRetry={d.reload} /> : <LoadingBlock label="Loading the workflow…" />}
      </div>
    )
  }
  const w = d.data.workflow
  return (
    <VariablesProvider w={w} onChanged={catalogChanged}>
      <article aria-label={w.title} className="min-w-0 space-y-4">
        {reviewing && <ReviewBar w={w} queue={queue} />}
        {d.stale && <StaleNote state={d} />}
        <Header w={w} sharing={d.data.sharing} onChanged={catalogChanged} />
        <StepsCard w={w} sharing={d.data.sharing} />
        <InputsAndOutputs />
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
              <Code>get_workflow</Code>. It gets this workflow only after you mark it reviewed, and then only through its own access: in
              full if every moment it cites is inside that access, only the steps it could have read itself otherwise (without the title,
              written from moments it may not see), or nothing. Steps whose evidence was deleted or expired are never given. Archived
              workflows are never released. Every answer is masked and receipted.
            </p>
            <a href={href("/receipts", { workflow: w.id })} className="item-link inline-flex items-center gap-1 text-xs font-medium">
              <ReceiptText className="size-3.5" aria-hidden /> Receipts that name this workflow
            </a>
          </div>
        </section>
      </article>
    </VariablesProvider>
  )
}

function Code({ children }: { children: ReactNode }) {
  return <code className="font-mono text-xs text-foreground">{children}</code>
}
