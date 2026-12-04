// One learned skill draft: its purpose, instructions, the quotes it stands on (rendered from memory as it is now), the
// learner's three checks, and the owner's Edit, Install and Dismiss.
import { useId, useState } from "react"
import { ChevronDown, ChevronRight, Download, Loader2, Pencil, Trash2 } from "lucide-react"
import { toast } from "sonner"
import { api, type LearnedEvidence, type LearnedSkill } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { dayKey, fmtAgo, fmtWhenDay } from "@/lib/format"
import { href } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import { Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { InstallDialog, InstallPills, plural } from "./shared"

const CHECKS = ["When to use it", "When not to", "Stays within bounds"]

export function LearnedCard({ d, targets, onChanged }: { d: LearnedSkill; targets: string[]; onChanged: () => void }) {
  const { online } = useConnection()
  const id = useId()
  const [open, setOpen] = useState<"instructions" | "evidence" | null>(null)
  const [dialog, setDialog] = useState<"edit" | "install" | "dismiss" | null>(null)
  const [busy, setBusy] = useState<"install" | "dismiss" | null>(null)
  const days = new Set(d.evidence.map((e) => e.timestamp.slice(0, 10))).size

  const install = async () => {
    setBusy("install")
    const r = await runAction(() => api.installLearnedSkill(d.id))
    setBusy(null)
    if (r?.installed) toast.success(`Installed for ${plural(r.installed.paths.length, "agent")}`)
    onChanged()
  }
  const dismiss = async () => {
    setBusy("dismiss")
    await runAction(() => api.dismissSkill(d.id), `Dismissed “${d.name}”`)
    setBusy(null)
    onChanged()
  }
  const toggle = (k: "instructions" | "evidence") => setOpen((o) => (o === k ? null : k))

  return (
    <article aria-labelledby={`${id}-name`} className="rounded-lg border p-3 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={`${id}-name`} className="font-mono text-[13px] font-medium">
          {d.name}
        </h3>
        <Pill tone="warn">Draft</Pill>
        <InstallPills states={d.installState} installed={!!d.installed} />
        {d.editedAt ? (
          <Pill title="The learner can no longer change it">Edited by you</Pill>
        ) : (
          d.yours && <Pill title="Unedited: a later run may improve it">The learner may refine it</Pill>
        )}
      </div>
      <p className="mt-1 text-[12.5px]">{d.description}</p>
      <p className="mt-1 text-muted-foreground">
        Seen on {plural(days, "day")} ({plural(d.evidence.length, "quote")}). Saved {fmtAgo(d.updatedAt)}
        {d.revision > 1 ? `, revision ${d.revision}` : ""}.
      </p>

      <div className="mt-2 flex flex-wrap gap-1.5">
        <Button
          size="xs"
          variant="ghost"
          onClick={() => toggle("instructions")}
          aria-expanded={open === "instructions"}
          aria-controls={`${id}-instructions`}
        >
          {open === "instructions" ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} Instructions and checks
        </Button>
        <Button size="xs" variant="ghost" onClick={() => toggle("evidence")} aria-expanded={open === "evidence"} aria-controls={`${id}-evidence`}>
          {open === "evidence" ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} Where it was seen
        </Button>
        <span className="flex-1" />
        <Button size="xs" variant="outline" disabled={!online || busy !== null} onClick={() => setDialog("edit")} aria-label={`Edit ${d.name}`}>
          <Pencil aria-hidden /> Edit
        </Button>
        <Button size="xs" disabled={!online || busy !== null} onClick={() => setDialog("install")} aria-label={`Install ${d.name}`}>
          {busy === "install" ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />}{" "}
          {d.installed ? "Install again" : "Install"}
        </Button>
        <Button
          size="xs"
          variant="ghost"
          disabled={!online || busy !== null}
          onClick={() => setDialog("dismiss")}
          aria-label={`Dismiss ${d.name}`}
        >
          {busy === "dismiss" ? <Loader2 className="animate-spin" aria-hidden /> : <Trash2 aria-hidden />} Dismiss
        </Button>
      </div>

      {open === "instructions" && (
        <div id={`${id}-instructions`} className="mt-2 space-y-2">
          <pre className="max-h-80 overflow-auto rounded-md bg-muted/60 p-2 font-mono text-xs whitespace-pre-wrap">{d.instructions}</pre>
          <div>
            <p className="font-medium">The learner's checks before saving</p>
            <dl className="mt-1 space-y-1">
              {d.scenarios.map((sc, i) => (
                <div key={i} className="grid grid-cols-[130px_1fr] gap-2">
                  <dt className="text-muted-foreground">{CHECKS[i] ?? `Check ${i + 1}`}</dt>
                  <dd>{sc}</dd>
                </div>
              ))}
            </dl>
          </div>
        </div>
      )}
      {open === "evidence" && (
        <ul id={`${id}-evidence`} className="mt-2 space-y-2" aria-label="Quotes it stands on">
          {d.evidence.map((e) => (
            <Quote key={e.ref} e={e} />
          ))}
        </ul>
      )}

      <EditDialog d={d} open={dialog === "edit"} onOpenChange={(o) => setDialog(o ? "edit" : null)} onSaved={onChanged} />
      <InstallDialog
        open={dialog === "install"}
        onOpenChange={(o) => setDialog(o ? "install" : null)}
        name={d.name}
        targets={targets}
        what="this draft"
        onConfirm={() => {
          setDialog(null)
          void install()
        }}
      />
      <ConfirmDialog
        open={dialog === "dismiss"}
        onOpenChange={(o) => setDialog(o ? "dismiss" : null)}
        title={`Dismiss “${d.name}”?`}
        confirmLabel="Dismiss"
        destructive
        onConfirm={() => {
          setDialog(null)
          void dismiss()
        }}
      >
        <p>The draft is deleted and the skill learner never proposes a skill with this name again.</p>
        {d.installed && <p>The copies you installed stay in your agents' folders: they are your files. Delete those folders to remove them.</p>}
      </ConfirmDialog>
    </article>
  )
}

function Quote({ e }: { e: LearnedEvidence }) {
  return (
    <li className="rounded-md border bg-muted/30 px-2.5 py-1.5">
      <p className="text-muted-foreground">
        {e.app} · {fmtWhenDay(e.timestamp)}
        {e.window ? ` · ${e.window}` : ""}{" "}
        <a href={href("/memory", { day: dayKey(new Date(e.timestamp)), m: e.ref })} className="item-link underline">
          Open in Memory
        </a>
      </p>
      {e.sourceUnavailable ? (
        <p className="text-warn-fg">Memory no longer holds this moment, so its quote is not shown.</p>
      ) : (
        <blockquote className="mt-0.5 border-l-2 pl-2 text-foreground">“{e.quote}”</blockquote>
      )}
    </li>
  )
}

function EditDialog({
  d,
  open,
  onOpenChange,
  onSaved,
}: {
  d: LearnedSkill
  open: boolean
  onOpenChange: (o: boolean) => void
  onSaved: () => void
}) {
  const id = useId()
  const [name, setName] = useState(d.name)
  const [description, setDescription] = useState(d.description)
  const [instructions, setInstructions] = useState(d.instructions)
  const [saving, setSaving] = useState(false)
  const reset = (o: boolean) => {
    if (o) {
      setName(d.name)
      setDescription(d.description)
      setInstructions(d.instructions)
    }
    onOpenChange(o)
  }
  const save = async () => {
    setSaving(true)
    const r = await runAction(
      () =>
        api.editSkill(d.id, {
          expected_revision: d.revision,
          name: name !== d.name ? name : undefined,
          description: description !== d.description ? description : undefined,
          instructions: instructions !== d.instructions ? instructions : undefined,
        }),
      "Saved",
    )
    setSaving(false)
    if (r) {
      onOpenChange(false)
      onSaved()
    }
  }
  const changed = name !== d.name || description !== d.description || instructions !== d.instructions
  return (
    <Dialog open={open} onOpenChange={reset}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Edit “{d.name}”</DialogTitle>
          <DialogDescription>
            Your words replace the learner's. Once you save, the skill learner can no longer change this draft.
            {d.installed ? " Installed copies are updated only when you install it again." : ""}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3 text-[12.5px]">
          <div className="space-y-1">
            <Label htmlFor={`${id}-name`}>Name</Label>
            <Input id={`${id}-name`} value={name} onChange={(e) => setName(e.target.value)} className="font-mono text-xs" aria-describedby={`${id}-name-help`} />
            <p id={`${id}-name-help`} className="text-xs text-muted-foreground">
              Lowercase words joined by hyphens. It becomes the folder's name.
            </p>
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${id}-desc`}>Description</Label>
            <Textarea id={`${id}-desc`} value={description} onChange={(e) => setDescription(e.target.value)} rows={2} />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${id}-inst`}>Instructions</Label>
            <Textarea id={`${id}-inst`} value={instructions} onChange={(e) => setInstructions(e.target.value)} rows={12} className="font-mono text-xs" />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => reset(false)}>
            Cancel
          </Button>
          <Button size="sm" disabled={saving || !changed || !name.trim() || !description.trim() || !instructions.trim()} onClick={() => void save()}>
            {saving && <Loader2 className="animate-spin" aria-hidden />} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
