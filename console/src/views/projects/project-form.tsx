// Create or edit a project: a name and the rule that says which of your moments belong to it. Kept on this Mac only.
import { useState, type ReactNode } from "react"
import { Loader2, Trash2 } from "lucide-react"
import { api, type Project, type ProjectScope } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { ConfirmDialog } from "@/components/confirm"

const EMPTY: ProjectScope = { name: "", apps: [], sites: [], windows: [], keywords: [] }

const list = (s: string) =>
  s
    .split(/[,\n]/)
    .map((x) => x.trim())
    .filter(Boolean)

export function ProjectDialog({
  open,
  onOpenChange,
  initial,
  project,
  onSaved,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** A new project's starting values (a teammate's project name, say). */
  initial?: ProjectScope | null
  /** Editing: the project as saved. */
  project?: Project
  onSaved: (p: Project) => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{project ? `Edit “${project.name}”` : "New project"}</DialogTitle>
          <DialogDescription>
            Say which of your moments belong to the project. This stays on this Mac: only the project's name travels, inside notes you share.
          </DialogDescription>
        </DialogHeader>
        {open && <ProjectForm start={project ?? initial ?? EMPTY} project={project} onSaved={onSaved} onCancel={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}

function ProjectForm({
  start,
  project,
  onSaved,
  onCancel,
}: {
  start: ProjectScope
  project?: Project
  onSaved: (p: Project) => void
  onCancel: () => void
}) {
  const { online } = useConnection()
  const [name, setName] = useState(start.name)
  const [apps, setApps] = useState(start.apps.join(", "))
  const [sites, setSites] = useState(start.sites.join(", "))
  const [windows, setWindows] = useState(start.windows.join(", "))
  const [keywords, setKeywords] = useState(start.keywords.join(", "))
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const scope: ProjectScope = { name: name.trim(), apps: list(apps), sites: list(sites), windows: list(windows), keywords: list(keywords) }
  const someRule = scope.apps.length + scope.sites.length + scope.windows.length + scope.keywords.length > 0
  const canSave = online && !saving && !!scope.name && someRule

  const save = async () => {
    if (!canSave) return
    setSaving(true)
    const p = await runAction(() => (project ? api.updateProject(project.id, scope) : api.createProject(scope)), project ? "Project saved" : "Project added")
    setSaving(false)
    if (p) {
      invalidate("team")
      onSaved(p)
    }
  }
  const remove = async () => {
    if (!project) return
    const r = await runAction(() => api.deleteProject(project.id), (x) => `Deleted “${project.name}”${x.drafts_removed ? ` and ${x.drafts_removed} draft(s)` : ""}`)
    if (r) {
      invalidate("team")
      onCancel()
    }
  }

  return (
    <form
      className="space-y-3"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <Field label="Name" hint="Teammates' notes for a project with the same name, case aside, show up under it.">
        <Input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} required className="h-8 text-[13px]" />
      </Field>
      <fieldset className="space-y-2 rounded-lg border p-3">
        <legend className="px-1 text-xs font-medium text-muted-foreground">Where the work happens (either; leave both empty for anywhere)</legend>
        <Field label="Apps" hint="Comma separated, as Memory shows them: Notion, Slack">
          <Input value={apps} onChange={(e) => setApps(e.target.value)} className="h-8 text-[13px]" />
        </Field>
        <Field label="Sites" hint="Domains, comma separated: support.orbitpay.dev (its subdomains count too)">
          <Input value={sites} onChange={(e) => setSites(e.target.value)} className="h-8 text-[13px]" />
        </Field>
      </fieldset>
      <fieldset className="space-y-2 rounded-lg border p-3">
        <legend className="px-1 text-xs font-medium text-muted-foreground">What it is about (either; leave both empty for anything)</legend>
        <Field label="Window titles" hint="Comma separated; * and ? are wildcards, and a plain word means a title containing it">
          <Input value={windows} onChange={(e) => setWindows(e.target.value)} className="h-8 text-[13px]" />
        </Field>
        <Field label="Keywords" hint="Comma separated; a moment that mentions one of them (refund also finds refunds)">
          <Input value={keywords} onChange={(e) => setKeywords(e.target.value)} className="h-8 text-[13px]" />
        </Field>
      </fieldset>
      {!someRule && <p className="text-xs text-muted-foreground">Add at least one app, site, window title or keyword.</p>}
      <DialogFooter className="items-center">
        {project && (
          <Button type="button" variant="ghost" size="sm" className="mr-auto text-bad-fg" disabled={!online} onClick={() => setDeleting(true)}>
            <Trash2 aria-hidden /> Delete project
          </Button>
        )}
        <Button type="button" variant="ghost" size="sm" onClick={onCancel}>
          Cancel
        </Button>
        <Button type="submit" size="sm" disabled={!canSave}>
          {saving && <Loader2 className="animate-spin" aria-hidden />} {project ? "Save" : "Add project"}
        </Button>
      </DialogFooter>
      {project && (
        <ConfirmDialog
          open={deleting}
          onOpenChange={setDeleting}
          title={`Delete “${project.name}”?`}
          confirmLabel="Delete"
          destructive
          onConfirm={() => void remove()}
        >
          <p>Its definition and the project agent's drafts for it are deleted from this Mac.</p>
          <p>Notes you already published stay with your teammates until you withdraw them.</p>
        </ConfirmDialog>
      )}
    </form>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="block space-y-1 text-xs text-muted-foreground">
      <span className="block font-medium text-foreground">{label}</span>
      {children}
      {hint && <span className="block">{hint}</span>}
    </label>
  )
}
