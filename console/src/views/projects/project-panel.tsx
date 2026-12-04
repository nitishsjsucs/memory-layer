// One project: its scope, the project agent's drafts, and the notes the library holds for it (latest status per member,
// decisions, handoffs), with a note of your own to write and share, and your published notes to withdraw.
import { useState } from "react"
import { ArrowRightLeft, FlaskConical, Gavel, ListChecks, Pencil, Share2, Undo2 } from "lucide-react"
import { api, type NoteType, type ProjectDetail, type ProjectNote, type ProjectsOverview, type ShareSource, type StatusState } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtWhen } from "@/lib/format"
import { navigate, useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingBlock } from "@/components/states"
import { Panel, plural } from "@/views/team/bits"
import { ShareDialog } from "@/views/team/share-dialog"
import { STATE_LABEL, StateSelect, TYPE_LABEL } from "./bits"
import { DraftsPanel } from "./drafts"
import { ProjectDialog } from "./project-form"


export function ProjectPanel({ id, overview, onChanged }: { id: string; overview: ProjectsOverview; onChanged: () => void }) {
  const { online } = useConnection()
  const detail = useAsync(() => api.project(id), [id], { enabled: online, refreshOn: ["team", "routine"] })
  const [editing, setEditing] = useState(false)
  const d = detail.data
  if (!d) {
    return (
      <div className="rounded-xl border bg-card">
        {detail.error ? (
          <ErrorBlock title="Couldn't load this project" error={detail.error} onRetry={detail.reload} />
        ) : (
          <LoadingBlock label="Loading the project…" />
        )}
      </div>
    )
  }
  const canPublish = !!overview.identity && overview.spaces > 0
  const reload = () => {
    detail.reload()
    onChanged()
  }
  return (
    <div className="min-w-0 space-y-4">
      <Panel
        id="project-scope"
        title={d.name}
        description={d.scope}
        actions={
          <Button size="xs" variant="outline" disabled={!online} onClick={() => setEditing(true)}>
            <Pencil aria-hidden /> Edit
          </Button>
        }
      >
        <p className="text-xs text-muted-foreground">
          {d.week
            ? `${plural(d.week.moments, "moment")} of yours in the last 7 days belong to it` +
              (d.week.readable != null ? `; the project agent could read ${d.week.readable} of them.` : ".")
            : "Moments are counted only when memoryd keeps its own index."}
        </p>
      </Panel>
      <ProjectDialog
        open={editing}
        onOpenChange={setEditing}
        project={d}
        onSaved={() => {
          setEditing(false)
          reload()
        }}
      />
      <SandboxRow d={d} />
      <DraftsPanel d={d} digest={overview.digest} canPublish={canPublish} onChanged={reload} />
      <Panel id="project-status" title="Where it stands" description="The latest status each member published, yours included. A newer status replaces the older one.">
        <NoteList notes={d.notes.statuses} empty="Nobody has published a status for this project yet." />
      </Panel>
      <Panel id="project-decisions" title="Decisions" description="Newest first.">
        <NoteList notes={d.notes.decisions} empty="No decisions published for this project yet." />
      </Panel>
      <Panel id="project-handoffs" title="Handoffs" description="Handed to you by a teammate, and the ones you wrote.">
        <NoteList notes={d.notes.handoffs} empty="Nothing handed to you for this project." />
        {d.notes.sent.length > 0 && (
          <div className="mt-3 space-y-2">
            <h3 className="text-xs font-medium text-muted-foreground">From you</h3>
            <NoteList notes={d.notes.sent} empty="" />
          </div>
        )}
      </Panel>
      <Panel id="project-write" title="Write a note" description="A decision, a status or a handoff for a named teammate, in your own words.">
        <NoteComposer project={d.name} canPublish={canPublish} />
      </Panel>
    </div>
  )
}

/* ---------------------------------------------------------------- notes */

function NoteList({ notes, empty }: { notes: ProjectNote[]; empty: string }) {
  if (!notes.length) return empty ? <p className="text-xs text-muted-foreground">{empty}</p> : null
  return (
    <ul className="space-y-2">
      {notes.map((n) => (
        <li key={n.id}>
          <NoteCard n={n} />
        </li>
      ))}
    </ul>
  )
}

const TYPE_ICON = { decision: Gavel, status: ListChecks, handoff: ArrowRightLeft }

function NoteCard({ n }: { n: ProjectNote }) {
  const { online } = useConnection()
  const [asking, setAsking] = useState(false)
  const Icon = TYPE_ICON[n.type] ?? ListChecks
  const who = n.own ? "You" : (n.author_name ?? "A teammate")
  const withdraw = async () => {
    setAsking(false)
    const r = await runAction(() => api.withdrawShared(n.id), "Withdrawn: teammates' Memory Layer deletes it on its next scan")
    if (r) invalidate("team", "receipt")
  }
  return (
    <article className="rounded-lg border bg-background/60 p-3" aria-label={`${TYPE_LABEL[n.type]} by ${who}`}>
      <header className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <Icon className="size-3.5" aria-hidden />
        <span className="font-medium text-foreground">{who}</span>
        <span>{fmtWhen(n.created)}</span>
        {n.version > 1 && <span>version {n.version}</span>}
        <Pill tone="outline">{TYPE_LABEL[n.type]}</Pill>
        {n.state && <Pill tone={n.state === "blocked" ? "warn" : n.state === "done" ? "ok" : "muted"}>{STATE_LABEL[n.state]}</Pill>}
        {n.to && <span>for {n.to}</span>}
        {n.own && (
          <Button size="xs" variant="ghost" className="ml-auto" disabled={!online} onClick={() => setAsking(true)}>
            <Undo2 aria-hidden /> Withdraw
          </Button>
        )}
      </header>
      <blockquote className="mt-2 border-l-2 pl-2.5 text-[13px] whitespace-pre-wrap" aria-label={n.own ? "Your text" : `${who}'s text`}>
        {n.text}
      </blockquote>
      {!n.own && <p className="mt-1.5 text-xs text-muted-foreground">Written by {who} on their Mac. Shown as they published it.</p>}
      <ConfirmDialog open={asking} onOpenChange={setAsking} title="Withdraw this note?" confirmLabel="Withdraw" destructive onConfirm={() => void withdraw()}>
        <p>Every Memory Layer in the space deletes its copy on its next scan.</p>
        <p>It cannot erase a copy a teammate made outside Memory Layer, and a member you unpinned keeps what they already read.</p>
      </ConfirmDialog>
    </article>
  )
}

function NoteComposer({ project, canPublish }: { project: string; canPublish: boolean }) {
  const { online } = useConnection()
  const [type, setType] = useState<NoteType>("decision")
  const [state, setState] = useState<StatusState>("in_progress")
  const [to, setTo] = useState("")
  const [text, setText] = useState("")
  const [sharing, setSharing] = useState(false)
  const source: ShareSource = {
    kind: "note",
    type,
    project,
    text: text.trim(),
    ...(type === "status" ? { state } : {}),
    ...(type === "handoff" ? { to: to.trim() } : {}),
  }
  const ready = online && canPublish && !!text.trim() && (type !== "handoff" || !!to.trim())
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-end gap-2">
        <label className="space-y-1 text-xs text-muted-foreground">
          <span className="block">Kind</span>
          <Select value={type} onValueChange={(v) => setType(v as NoteType)}>
            <SelectTrigger size="sm" className="w-36 text-[12.5px] text-foreground" aria-label="Kind of note">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(["decision", "status", "handoff"] as NoteType[]).map((t) => (
                <SelectItem key={t} value={t} className="text-[12.5px]">
                  {TYPE_LABEL[t]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>
        {type === "status" && (
          <label className="space-y-1 text-xs text-muted-foreground">
            <span className="block">State</span>
            <StateSelect value={state} onChange={setState} />
          </label>
        )}
        {type === "handoff" && (
          <label className="space-y-1 text-xs text-muted-foreground">
            <span className="block">For</span>
            <Input value={to} maxLength={120} onChange={(e) => setTo(e.target.value)} placeholder="A teammate's name" className="h-8 w-56 text-[13px]" />
          </label>
        )}
      </div>
      <Textarea
        aria-label="The note"
        value={text}
        maxLength={4000}
        onChange={(e) => setText(e.target.value)}
        placeholder={type === "decision" ? "What was decided, and why." : type === "status" ? "Where the project stands." : "What you hand over, and what they need to know."}
        className="min-h-20 text-[13px]"
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button size="sm" disabled={!ready} onClick={() => setSharing(true)}>
          <Share2 aria-hidden /> Preview and share
        </Button>
        <span className="text-xs text-muted-foreground">
          {canPublish ? "You see exactly what will be sealed before anything leaves this Mac." : "Set up your team on the Team screen to publish notes."}
        </span>
      </div>
      <ShareDialog
        open={sharing}
        onOpenChange={(o) => {
          setSharing(o)
          if (!o) invalidate("team")
        }}
        source={source}
        title={`${TYPE_LABEL[type].toLowerCase()} for ${project}`}
      />
    </div>
  )
}

/* ---------------------------------------------------------------- sandbox */

/** Sandbox only (memoryd dev): the guided demo's steps for shared project context. */
function SandboxRow({ d }: { d: ProjectDetail }) {
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const [busy, setBusy] = useState(false)
  if (!demo) return null
  const go = async <T,>(fn: () => Promise<T>, done: (r: T) => string) => {
    setBusy(true)
    await runAction(fn, done)
    setBusy(false)
    invalidate("team", "routine", "receipt", "consent")
  }
  return (
    <section aria-label="Sandbox steps" className="flex flex-wrap items-center gap-2 rounded-lg border border-dashed px-3 py-2 text-xs text-muted-foreground">
      <FlaskConical className="size-3.5" aria-hidden /> Sandbox:
      <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => go(api.demoTeamDecision, (r) => `${r.member} published a ${r.type} for ${r.project}`)}>
        A teammate's decision arrives
      </Button>
      <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => go(() => api.demoTeamDraft(d.id), () => "Replaying the sample draft run")}>
        Run the sample draft
      </Button>
      <Button
        size="xs"
        variant="outline"
        disabled={!online || busy || !d.drafts.length}
        onClick={() => go(() => api.demoTeamDraftPublish(d.drafts[0]?.id), (r) => `Shared the newest draft as a status${r.receipt_id != null ? `. Receipt #${r.receipt_id}` : ""}`)}
      >
        Share the newest draft
      </Button>
      <Button
        size="xs"
        variant="outline"
        disabled={!online || busy}
        onClick={() =>
          go(api.demoTeamContext, (r) => {
            const res = r.result as { decision?: string; items?: unknown[] }
            return res.decision === "consent_pending"
              ? `${r.agent} asked for team content: approve or deny it on the Agents screen, then ask again`
              : `${r.agent} asked for team content: ${res.decision}, ${plural(res.items?.length ?? 0, "item")}. See Receipts.`
          })
        }
      >
        An outside agent asks for team content
      </Button>
      <Button size="xs" variant="ghost" onClick={() => navigate("/receipts", { agent: "ml_team_digest" })}>
        The project agent's receipts
      </Button>
    </section>
  )
}
