// Reviewing workflows one after another (#/workflows?wf=<id>&review=1): mark this one, move to the next unreviewed.
// Keys: R reviewed, E needs edits, N or → next. Ignored while typing in a field or while a dialog is open (not the guided
// demo's panel, which handles → itself first).
import { useCallback, useEffect, useRef, useState } from "react"
import { Check, ChevronRight, Loader2, PencilLine, X } from "lucide-react"
import { api, type CatalogWorkflow, type ReviewStatus } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { navigate } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"

/** The next id after `id` in `queue`, wrapping round; null when nothing else is left. */
function nextIn(queue: string[], id: string): string | null {
  const i = queue.indexOf(id)
  const rest = i < 0 ? queue : [...queue.slice(i + 1), ...queue.slice(0, i)]
  return rest.find((x) => x !== id) ?? null
}

function typing(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null
  if (!el) return false
  return el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.getAttribute("role") === "slider"
}

export function ReviewBar({ w, queue }: { w: CatalogWorkflow; queue: string[] }) {
  const { online } = useConnection()
  const [busy, setBusy] = useState<ReviewStatus | null>(null)
  const next = nextIn(queue, w.id)
  const left = queue.filter((x) => x !== w.id).length

  const go = useCallback((id: string | null) => navigate("/workflows", id ? { wf: id, review: "1" } : { wf: w.id }), [w.id])
  const mark = useCallback(
    async (status: ReviewStatus) => {
      if (busy || !online) return
      if (w.reviewStatus === status && !w.reviewReset) return go(next)
      setBusy(status)
      const r = await runAction(
        () => api.editWorkflow(w.id, { expected_revision: w.revision, review_status: status }),
        status === "reviewed" ? "Marked reviewed" : "Marked needs edits",
      )
      setBusy(null)
      if (r) {
        invalidate("catalog")
        go(next)
      }
    },
    [busy, online, w, next, go],
  )

  // The latest handlers for the key listener, which is added once.
  const keys = useRef({ mark, go, next })
  keys.current = { mark, go, next }
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // The guided demo's panel (data-tour-panel) is a dialog that leaves the page usable, so it does not stop the keys.
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return
      if (document.querySelector("[role=dialog]:not([data-tour-panel]),[role=alertdialog]")) return
      const k = e.key.toLowerCase()
      if (k === "r") void keys.current.mark("reviewed")
      else if (k === "e") void keys.current.mark("needs_edits")
      else if (k === "n" || e.key === "ArrowRight") keys.current.go(keys.current.next)
      else return
      e.preventDefault()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  return (
    <div
      role="region"
      aria-label="Review one workflow after another"
      className="sticky top-0 z-20 flex flex-wrap items-center gap-2 rounded-xl border border-sky-500/40 bg-card px-3 py-2 shadow-sm"
    >
      <p className="min-w-[200px] flex-1 text-[13px]">
        <b className="font-semibold">Reviewing</b>
        <span className="text-muted-foreground">
          {" "}
          · {left === 0 ? "this is the last one not reviewed" : `${left} more not reviewed after this`}. Read it, then mark it.
        </span>
      </p>
      <Button size="sm" disabled={!online || !!busy} onClick={() => void mark("reviewed")} aria-keyshortcuts="r">
        {busy === "reviewed" ? <Loader2 className="animate-spin" /> : <Check />} Reviewed <Kbd>R</Kbd>
      </Button>
      <Button size="sm" variant="outline" disabled={!online || !!busy} onClick={() => void mark("needs_edits")} aria-keyshortcuts="e">
        {busy === "needs_edits" ? <Loader2 className="animate-spin" /> : <PencilLine />} Needs edits <Kbd>E</Kbd>
      </Button>
      <Button size="sm" variant="ghost" disabled={!next} onClick={() => go(next)} aria-keyshortcuts="n ArrowRight">
        Skip <ChevronRight /> <Kbd>N</Kbd>
      </Button>
      <Button size="sm" variant="ghost" onClick={() => go(null)} aria-label="Stop reviewing">
        <X /> Stop
      </Button>
    </div>
  )
}

function Kbd({ children }: { children: string }) {
  return (
    <kbd aria-hidden className="rounded border bg-muted px-1 font-mono text-xs leading-4 text-muted-foreground">
      {children}
    </kbd>
  )
}
