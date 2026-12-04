// The Projects screen: shared project context. Your projects (a name and a scope, kept on this Mac), what teammates
// published for each (their latest status, decisions, handoffs to you), your own notes, and the project agent's drafts.
// Everything that leaves this Mac goes through the Team share dialog: you preview it and press Share.
import { useState } from "react"
import { FolderKanban, Plus, Users } from "lucide-react"
import { api, type Project, type TeamReaders } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { purposeLabel } from "@/lib/format"
import { href, navigate, useAsync, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { EmptyState, PageHeader } from "@/components/bits"
import { ErrorBlock, LoadingBlock, StaleNote } from "@/components/states"
import { plural } from "@/views/team/bits"
import { ProjectDialog } from "./project-form"
import { ProjectPanel } from "./project-panel"

export function ProjectsView() {
  const { online } = useConnection()
  const { query } = useRoute()
  const overview = useAsync(() => api.projects(), [], { enabled: online, refreshOn: ["team", "routine", "consent", "agents", "policy"] })
  const [creating, setCreating] = useState<string | null>(null)
  const o = overview.data
  const chosen = o?.projects.find((p) => p.id === query.get("project")) ?? o?.projects[0] ?? null

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1180px] space-y-4">
        <PageHeader
          title="Projects"
          description={
            <>
              Where your projects stand, from the notes you and your teammates chose to publish. A project's definition stays on this Mac; only
              its name travels, inside notes you share from here or from the{" "}
              <a href={href("/team")} className="underline underline-offset-2 hover:text-foreground">
                Team screen
              </a>
              .
            </>
          }
          actions={<StaleNote state={overview} />}
        />
        {!o ? (
          <div className="rounded-xl border bg-card">
            {overview.error ? (
              <ErrorBlock title="Couldn't load your projects" error={overview.error} onRetry={overview.reload} />
            ) : (
              <LoadingBlock label="Loading your projects…" />
            )}
          </div>
        ) : (
          <>
            <ReadersLine readers={o.readers} />
            {(!o.identity || o.spaces === 0) && (
              <p className="flex flex-wrap items-center gap-2 rounded-lg border border-warn-bd bg-warn-bg px-3 py-2 text-xs text-warn-fg" role="note">
                {!o.identity ? "You have no team identity yet," : "You have not joined a team space yet,"} so you can define projects and get
                drafts, but not publish notes or read your teammates'.
                <a href={href("/team")} className="inline-flex items-center gap-1 font-medium underline underline-offset-2">
                  <Users className="size-3.5" aria-hidden /> Set up your team
                </a>
              </p>
            )}
            {o.projects.length === 0 ? (
              <div className="rounded-xl border bg-card">
                <EmptyState
                  icon={FolderKanban}
                  title="No projects yet"
                  action={
                    <Button size="sm" disabled={!online} onClick={() => setCreating("")}>
                      <Plus aria-hidden /> New project
                    </Button>
                  }
                >
                  A project is a name and the apps, sites, window titles or words that mark its work in your memory. Teammates' notes for a project
                  with the same name show up here.
                </EmptyState>
                <Unmatched names={o.unmatched} onAdd={setCreating} className="border-t px-4 py-3" />
              </div>
            ) : (
              <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <nav aria-label="Your projects" className="space-y-2">
                  <Button size="sm" variant="outline" className="w-full" disabled={!online} onClick={() => setCreating("")}>
                    <Plus aria-hidden /> New project
                  </Button>
                  <ul className="space-y-1.5">
                    {o.projects.map((p) => (
                      <li key={p.id}>
                        <ProjectLink p={p} current={p.id === chosen?.id} />
                      </li>
                    ))}
                  </ul>
                  <Unmatched names={o.unmatched} onAdd={setCreating} className="rounded-lg border bg-card px-3 py-2" />
                </nav>
                {chosen && <ProjectPanel key={chosen.id} id={chosen.id} overview={o} onChanged={overview.reload} />}
              </div>
            )}
          </>
        )}
      </div>
      <ProjectDialog
        open={creating !== null}
        onOpenChange={(open) => !open && setCreating(null)}
        initial={creating ? { name: creating, apps: [], sites: [], windows: [], keywords: [] } : null}
        onSaved={(p) => {
          setCreating(null)
          overview.reload()
          navigate("/projects", { project: p.id })
        }}
      />
    </div>
  )
}

function ProjectLink({ p, current }: { p: Project; current: boolean }) {
  const news = p.counts.handoffs + p.counts.drafts
  return (
    <a
      href={href("/projects", { project: p.id })}
      aria-current={current ? "page" : undefined}
      className={cn(
        "block rounded-lg border bg-card px-3 py-2 text-left transition-colors hover:bg-accent/60",
        current && "border-primary/60 bg-accent/50",
      )}
    >
      <span className="block truncate text-[13px] font-medium">{p.name}</span>
      <span className="block text-xs text-muted-foreground">
        {p.week ? `${plural(p.week.moments, "moment")} in the last 7 days` : "Moments not counted"}
        {news > 0 && ` · ${[p.counts.handoffs && plural(p.counts.handoffs, "handoff"), p.counts.drafts && plural(p.counts.drafts, "draft")].filter(Boolean).join(", ")}`}
      </span>
    </a>
  )
}

/** Project names teammates write about that none of yours has: one press starts a project with that name. */
function Unmatched({ names, onAdd, className }: { names: string[]; onAdd: (name: string) => void; className?: string }) {
  if (!names.length) return null
  return (
    <div className={cn("space-y-1 text-xs text-muted-foreground", className)}>
      <p>Teammates also publish notes for:</p>
      <ul className="flex flex-wrap gap-1.5">
        {names.map((n) => (
          <li key={n}>
            <Button size="xs" variant="outline" onClick={() => onAdd(n)} aria-label={`Add a project named ${n}`}>
              <Plus aria-hidden /> {n}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** One line on which of the owner's agents can read team content, with a link to where that is decided. */
function ReadersLine({ readers }: { readers: TeamReaders }) {
  const who = readers.agents.map(
    (a) =>
      `${a.name} (${a.purposes
        .map((p) => `${purposeLabel(p.purpose)}, up to ${plural(p.team_items, "item")}${p.via === "consent" ? ", approved request" : ""}`)
        .join("; ")})`,
  )
  return (
    <p className="rounded-lg border bg-card px-3 py-2 text-xs text-muted-foreground">
      <span className="font-medium text-foreground">Agents that can read team content: </span>
      {who.length ? who.join(", ") : "none of your agents right now"}.
      {readers.requestable.length > 0 &&
        ` Any agent can ask for ${readers.requestable.map(purposeLabel).join(" or ")}; you approve each request.`}{" "}
      Team content is only what you and your teammates published, never your memory; it is masked and counts against the agent's budget.{" "}
      <a href={href("/agents")} className="underline underline-offset-2 hover:text-foreground">
        Decide on the Agents screen
      </a>
      .
    </p>
  )
}
