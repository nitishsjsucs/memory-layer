// The project agent's drafts for one project: ask for one (a first-use disclosure says what is sent where), see how
// the run went and which bullets memoryd dropped, edit a draft, open what each bullet is based on, and share it as a
// status through the share dialog. A draft never leaves this Mac by itself.
import { useState } from "react"
import { CircleAlert, ExternalLink, Loader2, Plus, ReceiptText, Share2, Sparkles, Trash2 } from "lucide-react"
import { api, type DigestInfo, type DigestRun, type DigestRunState, type ProjectDetail, type ProjectDraft, type StatusState } from "@/lib/api"
import { hasSeen, setSeen } from "@/lib/ack"
import { runAction, useConnection } from "@/lib/app-data"
import { dayKey, fmtWhen } from "@/lib/format"
import { href } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { ConfirmDialog } from "@/components/confirm"
import { Panel, plural } from "@/views/team/bits"
import { ShareDialog } from "@/views/team/share-dialog"
import { StateSelect } from "./bits"

const SEEN_KEY = "team-digest-send"

const RUN_LABEL: Record<DigestRunState, string> = {
  starting: "Starting",
  running: "Reading the project's moments",
  finished: "Finished",
  failed: "Failed",
  timed_out: "Timed out",
  stopped: "Stopped",
}

const MASK_WORDS: Record<string, string> = { EMAIL: "email addresses", PHONE: "phone numbers", API_KEY: "API keys", CARD: "card numbers" }

export function DraftsPanel({
  d,
  digest,
  canPublish,
  onChanged,
}: {
  d: ProjectDetail
  digest: DigestInfo | null
  canPublish: boolean
  onChanged: () => void
}) {
  const { online } = useConnection()
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const active = !!digest?.running || d.run?.state === "running" || d.run?.state === "starting"
  const blocked = !!digest?.busy && !active
  const start = async () => {
    setBusy(true)
    await runAction(() => api.startDigest(d.id), "The project agent started")
    setBusy(false)
    onChanged()
    invalidate("routine", "team")
  }
  const a = digest?.access
  return (
    <Panel
      id="project-drafts"
      title="Drafts from the project agent"
      description="It reads your moments inside this project's scope and drafts a status, each bullet citing what it is based on. A draft is yours to edit; nothing is published until you press Share."
      actions={
        <a
          href={href("/receipts", { agent: "ml_team_digest" })}
          className="inline-flex items-center gap-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
        >
          <ReceiptText className="size-3.5" aria-hidden /> Its receipts
        </a>
      }
    >
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            disabled={!online || busy || active || blocked || !digest}
            onClick={() => (hasSeen(SEEN_KEY) ? void start() : setAsking(true))}
          >
            {active ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />} Ask for a draft
          </Button>
          {!digest && <span className="text-xs text-muted-foreground">The project agent is not available in this Memory Layer.</span>}
        </div>
        {blocked && (
          <p className="flex items-start gap-1.5 text-xs text-warn-fg">
            <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> The model is busy: {digest?.busy}. Try again when it finishes.
          </p>
        )}
        {d.run && <RunLine run={d.run} />}
        {d.drafts.length === 0 ? (
          <p className="text-xs text-muted-foreground">No drafts for this project.</p>
        ) : (
          <ul className="space-y-3">
            {d.drafts.map((dr) => (
              <li key={dr.id}>
                <DraftEditor key={`${dr.id}:${dr.updated}`} projectId={d.id} dr={dr} canPublish={canPublish} />
              </li>
            ))}
          </ul>
        )}
      </div>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title="Start the project agent?"
        confirmLabel="Ask for a draft"
        onConfirm={() => {
          setSeen(SEEN_KEY)
          setAsking(false)
          void start()
        }}
      >
        <p>
          It is Claude Code, run on this Mac with <b className="text-foreground">your own Claude Code login</b> (model{" "}
          <b className="text-foreground">{digest?.model}</b>) and connected only to memoryd.
        </p>
        <p>
          It reads only your moments inside “{d.name}”'s scope
          {a ? `, from the last ${Math.round(a.lookback_hours / 24)} days, at most ${a.max_items} moments and ${a.max_chars.toLocaleString()} characters per read` : ""}
          {a?.masked.length ? `, with ${a.masked.map((m) => MASK_WORDS[m] ?? m.toLowerCase()).join(", ")} masked` : ""}. They are{" "}
          <b className="text-foreground">sent to Claude</b> through your login so it can write the draft. It cannot read anything else: not the
          rest of your memory, not your teammates' notes.
        </p>
        <p>Every read writes a receipt. memoryd keeps a bullet only if every moment it cites is inside the project, and drops the rest.</p>
        <p>The draft stays on this Mac until you press Share. You're asked once on this Mac.</p>
      </ConfirmDialog>
    </Panel>
  )
}

function RunLine({ run }: { run: DigestRun }) {
  const bad = run.state === "failed" || run.state === "timed_out"
  return (
    <div className="space-y-1 rounded-md border bg-background/60 px-3 py-2 text-xs" role="status">
      <p className={bad ? "text-bad-fg" : "text-muted-foreground"}>
        Last run: {RUN_LABEL[run.state]}
        {run.started_at && `, started ${fmtWhen(run.started_at)}`}
        {run.driver === "replay" && " (the hand-written sample run, no model)"}
        {run.error && `: ${run.error}`}
      </p>
      {run.dropped.length > 0 && (
        <details>
          <summary className="cursor-pointer text-muted-foreground">memoryd dropped {plural(run.dropped.length, "bullet")}</summary>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
            {run.dropped.map((x, i) => (
              <li key={i}>
                Bullet {x.bullet}: {x.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

interface Line {
  id?: string
  text: string
}

function DraftEditor({ projectId, dr, canPublish }: { projectId: string; dr: ProjectDraft; canPublish: boolean }) {
  const { online } = useConnection()
  const [lines, setLines] = useState<Line[]>(dr.bullets.map((b) => ({ id: b.id, text: b.text })))
  const [state, setState] = useState<StatusState>(dr.state)
  const [saving, setSaving] = useState(false)
  const [discarding, setDiscarding] = useState(false)
  const [sharing, setSharing] = useState(false)
  const byId = new Map(dr.bullets.map((b) => [b.id, b]))
  const dirty =
    state !== dr.state || lines.length !== dr.bullets.length || lines.some((l, i) => l.id !== dr.bullets[i]?.id || l.text.trim() !== dr.bullets[i]?.text)
  const kept = lines.filter((l) => l.text.trim())

  const save = async () => {
    setSaving(true)
    const r = await runAction(() => api.editDraft(projectId, dr.id, { state, bullets: kept.map((l) => ({ ...(l.id ? { id: l.id } : {}), text: l.text.trim() })) }), "Draft saved")
    setSaving(false)
    if (r) invalidate("team")
  }
  const discard = async () => {
    setDiscarding(false)
    const r = await runAction(() => api.discardDraft(projectId, dr.id), "Draft discarded")
    if (r) invalidate("team")
  }
  const label = `Draft from ${fmtWhen(dr.created)}`
  return (
    <article className="space-y-2 rounded-lg border bg-background/60 p-3" aria-label={label}>
      <header className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{label}</span>
        <label className="flex items-center gap-1.5">
          State <StateSelect value={state} onChange={setState} label={`State of the ${label.toLowerCase()}`} />
        </label>
        {dr.published.length > 0 && (
          <span>
            Shared as version {dr.published[dr.published.length - 1].version}, {fmtWhen(dr.published[dr.published.length - 1].at)}
          </span>
        )}
      </header>
      <ol className="space-y-2">
        {lines.map((l, i) => {
          const b = l.id ? byId.get(l.id) : undefined
          return (
            <li key={l.id ?? `new-${i}`} className="space-y-1">
              <div className="flex items-start gap-1.5">
                <span className="mt-1.5 w-5 shrink-0 text-right font-mono text-xs text-muted-foreground">{i + 1}.</span>
                <Textarea
                  aria-label={`Bullet ${i + 1}`}
                  value={l.text}
                  maxLength={1000}
                  onChange={(e) => setLines((xs) => xs.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))}
                  className="min-h-12 text-[13px]"
                />
                <Button size="icon-xs" variant="ghost" aria-label={`Remove bullet ${i + 1}`} onClick={() => setLines((xs) => xs.filter((_, j) => j !== i))}>
                  <Trash2 aria-hidden />
                </Button>
              </div>
              <div className="pl-6.5">
                {b && b.cites.length > 0 ? (
                  <details className="text-xs text-muted-foreground">
                    <summary className="cursor-pointer">What this is based on: {plural(b.cites.length, "moment")}</summary>
                    <ul className="mt-1 space-y-0.5 pl-4">
                      {b.cites.map((c) => (
                        <li key={c.ref}>
                          <a
                            href={href("/memory", { day: dayKey(new Date(c.timestamp)), m: c.ref })}
                            className="inline-flex items-center gap-1 underline-offset-2 hover:text-foreground hover:underline"
                          >
                            {fmtWhen(c.timestamp)} · {c.app} <ExternalLink className="size-3" aria-hidden />
                            <span className="sr-only">(open this moment on the Memory screen)</span>
                          </a>
                        </li>
                      ))}
                    </ul>
                    <p className="mt-1">These stay on this Mac; teammates get only the words you share.</p>
                  </details>
                ) : (
                  <p className="text-xs text-muted-foreground">{b ? "Based on nothing the agent cited." : "Your own line: based on nothing the agent cited."}</p>
                )}
              </div>
            </li>
          )
        })}
      </ol>
      <div className="flex flex-wrap items-center gap-2">
        <Button size="xs" variant="ghost" onClick={() => setLines((xs) => [...xs, { text: "" }])}>
          <Plus aria-hidden /> Add a line
        </Button>
        <span className="flex-1" />
        <Button size="xs" variant="ghost" className="text-bad-fg" disabled={!online} onClick={() => setDiscarding(true)}>
          <Trash2 aria-hidden /> Discard
        </Button>
        <Button size="xs" variant="outline" disabled={!online || saving || !dirty || kept.length === 0} onClick={() => void save()}>
          {saving && <Loader2 className="animate-spin" aria-hidden />} Save edits
        </Button>
        <Button size="xs" disabled={!online || dirty || !canPublish} onClick={() => setSharing(true)} title={dirty ? "Save your edits first" : undefined}>
          <Share2 aria-hidden /> Share as a status
        </Button>
      </div>
      {dirty && <p className="text-xs text-muted-foreground">Save your edits to share them.</p>}
      {!canPublish && <p className="text-xs text-muted-foreground">Set up your team on the Team screen to share this draft.</p>}
      <ShareDialog
        open={sharing}
        onOpenChange={(o) => {
          setSharing(o)
          if (!o) invalidate("team")
        }}
        source={{ kind: "note", type: "status", project: dr.project, state: dr.state, text: dr.note_text, draft: dr.id }}
        title={`status for ${dr.project}`}
      />
      <ConfirmDialog open={discarding} onOpenChange={setDiscarding} title="Discard this draft?" confirmLabel="Discard" destructive onConfirm={() => void discard()}>
        <p>It is deleted from this Mac. A status you already shared from it stays until you withdraw it.</p>
      </ConfirmDialog>
    </article>
  )
}
