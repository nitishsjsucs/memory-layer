// The Skills screen: drafts the skill learner saved, skill drafts made from workflows, skills installed in the agents'
// folders, names the owner dismissed, and the learner itself. One read (GET /v1/skills), refreshed by memoryd's
// `routine`, `forget` and `catalog` events, never polled.
import { useState } from "react"
import { BookOpenCheck, Download, Info, Loader2, Sparkles, X } from "lucide-react"
import { toast } from "sonner"
import { api, type SkillsOverview, type WorkflowSkill } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtWhenDay } from "@/lib/format"
import { href, useAsync } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { EmptyState, PageHeader, Pill, SectionLabel } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { PathText } from "@/components/path"
import { LearnerPanel } from "./learner-panel"
import { LearnedCard } from "./learned-card"
import { FILE_STATE, InstallDialog, InstallPills, plural } from "./shared"

const REMOVAL_REASON: Record<string, string> = {
  forget: "Forget removed a moment it quoted",
  excluded: "a new exclusion removed a moment it quoted",
  expired: "a moment it quoted passed your retention period",
}

export function SkillsView() {
  const { online } = useConnection()
  const s = useAsync(() => api.skills(), [], { enabled: online, refreshOn: ["routine", "forget", "catalog"] })
  const data = s.data
  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto flex max-w-[1180px] flex-col gap-4">
        <PageHeader
          title="Skills"
          description="Small instructions your AI agents load when a job comes up. The skill learner drafts one when it sees you use the same method on two different days; workflow skills are drafted from the maps you review. Nothing reaches an agent's folder until you install it."
          actions={<StaleNote state={s} />}
        />
        {!data ? (
          <div className="rounded-xl border bg-card">
            {s.error ? (
              <ErrorBlock title="Skills could not be loaded" error={s.error} onRetry={s.reload} />
            ) : online ? (
              <LoadingRows rows={4} label="Loading skills" />
            ) : (
              <EmptyState icon={Sparkles} title="Waiting for memoryd" />
            )}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 @3xl/main:grid-cols-[1fr_340px]">
            <div className="min-w-0 space-y-4">
              <Removals removals={data.removals} />
              <Learned data={data} onChanged={s.reload} />
              <FromWorkflows data={data} onChanged={s.reload} />
              <Installed data={data} />
              <Dismissed data={data} />
            </div>
            <div className="space-y-4">
              <LearnerPanel learner={data.learner} onChanged={s.reload} />
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

/** Content-free notices: how many learned drafts went because the moments they quoted are gone. */
function Removals({ removals }: { removals: SkillsOverview["removals"] }) {
  if (!removals.length) return null
  return (
    <section aria-label="Drafts removed" className="space-y-1.5 rounded-xl border border-warn-bd bg-warn-bg/40 px-3 py-2 text-[12.5px]">
      {removals.slice(0, 3).map((r) => (
        <p key={`${r.at}-${r.reason}`} className="flex items-start gap-1.5">
          <Info className="mt-0.5 size-3.5 shrink-0 text-warn-fg" aria-hidden />
          <span>
            {fmtWhenDay(r.at)}: {plural(r.count, "learned draft was", "learned drafts were")} deleted because{" "}
            {REMOVAL_REASON[r.reason] ?? "a moment it quoted is gone"}. It can be learned again from what remains.
          </span>
        </p>
      ))}
    </section>
  )
}

function Learned({ data, onChanged }: { data: SkillsOverview; onChanged: () => void }) {
  return (
    <section data-tour="skills-learned" aria-labelledby="sk-learned" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={data.learned.length ? <span>{plural(data.learned.length, "draft")}</span> : undefined}>
        <span id="sk-learned">Learned drafts</span>
      </SectionLabel>
      {data.learned.length ? (
        <ul className="mt-3 space-y-3">
          {data.learned.map((d) => (
            <li key={d.id}>
              <LearnedCard d={d} targets={data.targets} onChanged={onChanged} />
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState icon={BookOpenCheck} title="No learned drafts" className="py-6">
          {data.learner.available && data.learner.on
            ? "The skill learner saves one when it sees the same method on two different days."
            : "Turn on the skill learner, or run it once, to look for a method you repeat."}
        </EmptyState>
      )}
    </section>
  )
}

function FromWorkflows({ data, onChanged }: { data: SkillsOverview; onChanged: () => void }) {
  const { online } = useConnection()
  const [asking, setAsking] = useState<WorkflowSkill | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const install = async (w: WorkflowSkill) => {
    setBusy(w.workflowId)
    const r = await runAction(() => api.installSkill(w.workflowId))
    setBusy(null)
    if (r?.installed) toast.success(`Installed for ${plural(r.installed.paths.length, "agent")}`)
    onChanged()
  }
  return (
    <section aria-labelledby="sk-workflows" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>
        <span id="sk-workflows">From your workflows</span>
      </SectionLabel>
      {data.fromWorkflows.length ? (
        <ul className="mt-3 space-y-2">
          {data.fromWorkflows.map((w) => (
            <li key={w.workflowId} className="rounded-lg border p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-xs font-medium">{w.name}</span>
                <InstallPills states={w.installState} installed={!!w.installed} />
                <span className="flex-1" />
                <Button
                  size="xs"
                  disabled={!online || busy !== null || !w.workflowExists}
                  onClick={() => setAsking(w)}
                  aria-label={`${w.installed ? "Install again" : "Install"} ${w.name}`}
                >
                  {busy === w.workflowId ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}{" "}
                  {w.installed ? "Install again" : "Install"}
                </Button>
              </div>
              <p className="mt-1 text-muted-foreground">{w.description}</p>
              <p className="mt-1 text-muted-foreground">
                {w.workflowExists ? (
                  <>
                    Drafted from{" "}
                    <a href={href("/workflows", { wf: w.workflowId })} className="item-link underline">
                      {w.workflowTitle || "a workflow"}
                    </a>{" "}
                    {fmtAgo(w.createdAt)}.
                  </>
                ) : (
                  "Its workflow is gone."
                )}
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">
          None yet. Open a workflow you reviewed and draft its skill under <i>Reuse it</i>.
        </p>
      )}
      <InstallDialog
        open={asking !== null}
        onOpenChange={(o) => !o && setAsking(null)}
        name={asking?.name ?? ""}
        targets={data.targets}
        what="this workflow"
        onConfirm={() => {
          const w = asking
          setAsking(null)
          if (w) void install(w)
        }}
      />
    </section>
  )
}

function Installed({ data }: { data: SkillsOverview }) {
  return (
    <section aria-labelledby="sk-installed" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>
        <span id="sk-installed">Installed in your agents</span>
      </SectionLabel>
      {data.installed.length ? (
        <ul className="mt-3 space-y-2">
          {data.installed.map((x) => (
            <li key={x.name} className="rounded-lg border p-3 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono font-medium">{x.name}</span>
                <Pill>{x.source === "learned" ? "Learned" : "From a workflow"}</Pill>
              </div>
              <ul className="mt-1.5 space-y-1">
                {x.locations.map((l) => (
                  <li key={l.path} className="flex flex-wrap items-center gap-2">
                    <PathText path={l.path} className="text-muted-foreground" />
                    <Pill tone={FILE_STATE[l.state]?.tone ?? "muted"}>{FILE_STATE[l.state]?.label ?? l.state}</Pill>
                    {l.installedAt && <span className="text-muted-foreground">installed {fmtAgo(l.installedAt)}</span>}
                  </li>
                ))}
              </ul>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-xs text-muted-foreground">
          Memory Layer has installed no skill. It looks in{" "}
          {data.targets.length
            ? data.targets.map((t, i) => (
                <span key={t}>
                  {i > 0 && (i === data.targets.length - 1 ? " and " : ", ")}
                  <PathText path={t} />
                </span>
              ))
            : "your agents' skill folders"}
          .
        </p>
      )}
    </section>
  )
}

function Dismissed({ data }: { data: SkillsOverview }) {
  if (!data.dismissed.length) return null
  return (
    <section aria-labelledby="sk-dismissed" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>
        <span id="sk-dismissed">Dismissed</span>
      </SectionLabel>
      <p className="mt-1 text-xs text-muted-foreground">
        The skill learner never proposes these names again. If you forget the moments one was learned from, its name is cleared too.
      </p>
      <ul className="mt-2 flex flex-wrap gap-1.5">
        {data.dismissed.map((x) => (
          <li key={x.name}>
            <Pill title={x.at ? `Dismissed ${fmtWhenDay(x.at)}` : undefined}>
              <X className="size-3" aria-hidden /> <span className="font-mono">{x.name}</span>
            </Pill>
          </li>
        ))}
      </ul>
    </section>
  )
}

