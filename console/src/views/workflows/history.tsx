import { useState } from "react"
import { ChevronDown, ChevronRight, History } from "lucide-react"
import { api, type WorkflowDetail } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtAgo } from "@/lib/format"
import { useNow } from "@/lib/hooks"
import { Button } from "@/components/ui/button"

export function VersionHistory({ d, onChanged }: { d: WorkflowDetail; onChanged: () => void }) {
  const { online } = useConnection()
  const now = useNow(60_000)
  const [open, setOpen] = useState(false)
  if (!d.versions.length) return null
  const restore = async (rev: number) => {
    const r = await runAction(
      () => api.editWorkflow(d.workflow.id, { expected_revision: d.workflow.revision, restore_revision: rev }),
      `Restored revision ${rev}`,
    )
    if (r) onChanged()
  }
  return (
    <section aria-label="Earlier versions" className="rounded-xl border bg-card p-4 shadow-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-controls="wf-versions"
        className="flex w-full items-center gap-2 rounded-sm text-left"
      >
        <History className="size-3.5 text-muted-foreground" aria-hidden />
        <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Earlier versions</span>
        <span className="text-xs text-muted-foreground">{d.versions.length}</span>
        <span className="flex-1" />
        {open ? <ChevronDown className="size-3.5" aria-hidden /> : <ChevronRight className="size-3.5" aria-hidden />}
      </button>
      {open && (
        <ul id="wf-versions" className="mt-2 divide-y">
          {[...d.versions].reverse().map((v) => (
            <li key={`${v.revision}-${v.savedAt}`} className="flex items-center gap-3 py-1.5 text-xs">
              <span className="tabular">Revision {v.revision}</span>
              <span className="text-muted-foreground">
                replaced {fmtAgo(v.savedAt, now)} by {v.by === "owner" ? "your edit" : "the agents"}
              </span>
              <span className="flex-1" />
              <Button size="xs" variant="ghost" disabled={!online} onClick={() => restore(v.revision)} aria-label={`Restore revision ${v.revision}`}>
                Restore
              </Button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
