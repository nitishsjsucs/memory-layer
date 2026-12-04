// The frames behind one workflow step: the screenshots of its verified evidence, chosen by memoryd (no agent sees a
// frame). The owner can move a frame earlier or later and hide it; that choice is saved on the workflow as references
// and order only (`frameLayout`), and the agents' later rewrites keep it.
import { useEffect, useState } from "react"
import { ArrowLeft, ArrowRight, Eye, EyeOff } from "lucide-react"
import type { Stage } from "@/lib/api"
import { framesApi, frameNumber, hasFrame, type FrameLayout, type WithFrameLayout } from "@/lib/api/frames"
import { runAction, useConnection } from "@/lib/app-data"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { FramesNote, FrameThumb } from "./frame"

interface Shot {
  ref: string
  app: string
  timestamp: string
}

/** A step's frames in evidence order, one per picture ("frame:12" and "ax:12" are the same frame). */
export function stepShots(s: Stage): Shot[] {
  const seen = new Set<string>()
  const out: Shot[] = []
  for (const e of s.evidence) {
    if (!hasFrame(e.ref) || seen.has(frameNumber(e.ref))) continue
    seen.add(frameNumber(e.ref))
    out.push({ ref: e.ref, app: e.app, timestamp: e.timestamp })
  }
  return out
}

function arrange(shots: Shot[], layout: FrameLayout): Shot[] {
  const rank = (r: string) => {
    const i = layout.order.indexOf(r)
    return i < 0 ? layout.order.length : i
  }
  return shots.map((s, i) => ({ s, i })).sort((a, b) => rank(a.s.ref) - rank(b.s.ref) || a.i - b.i).map((x) => x.s)
}

/** This step's refs, in `refs` order, placed where the step's first frame sat in the workflow-wide order. */
function withStepOrder(order: string[], refs: string[]): string[] {
  const mine = new Set(refs)
  const first = order.findIndex((r) => mine.has(r))
  const rest = order.filter((r) => !mine.has(r))
  const at = first < 0 ? rest.length : order.slice(0, first).filter((r) => !mine.has(r)).length
  return [...rest.slice(0, at), ...refs, ...rest.slice(at)]
}

export function StepFrames({ w, stage, index }: { w: WithFrameLayout; stage: Stage; index: number }) {
  const { online: connected } = useConnection()
  const saved: FrameLayout = w.frameLayout ?? { order: [], hidden: [] }
  // The layout shown right away while it saves, and the revision to save against (an edit moves it on).
  const [local, setLocal] = useState<{ layout: FrameLayout; revision: number } | null>(null)
  const [busy, setBusy] = useState(false)
  useEffect(() => setLocal(null), [w.revision, w.id])
  const layout = local?.layout ?? saved
  const revision = local?.revision ?? w.revision

  const online = connected && !busy
  const shots = arrange(stepShots(stage), layout)
  const hidden = new Set(layout.hidden)
  const shown = shots.filter((s) => !hidden.has(s.ref))
  const hiddenHere = shots.length - shown.length
  const firstFramed = w.stages.findIndex((s) => stepShots(s).length > 0)
  const n = index + 1

  if (!stage.evidence.length) return null

  const save = async (next: FrameLayout) => {
    setBusy(true)
    setLocal({ layout: next, revision })
    const r = await runAction(() => framesApi.saveFrameLayout(w.id, revision, next))
    setBusy(false)
    if (r) {
      setLocal({ layout: r.workflow.frameLayout ?? { order: [], hidden: [] }, revision: r.workflow.revision })
      invalidate("catalog")
    } else setLocal(null)
  }
  const move = (i: number, by: -1 | 1) => {
    const all = shots.map((s) => s.ref)
    const a = all.indexOf(shown[i].ref)
    const b = all.indexOf(shown[i + by].ref)
    ;[all[a], all[b]] = [all[b], all[a]]
    void save({ ...layout, order: withStepOrder(layout.order, all) })
  }
  const hide = (ref: string) => void save({ order: withStepOrder(layout.order, shots.map((s) => s.ref)), hidden: [...layout.hidden, ref] })
  const showAll = () => {
    const mine = new Set(shots.map((s) => s.ref))
    void save({ ...layout, hidden: layout.hidden.filter((r) => !mine.has(r)) })
  }

  return (
    <section aria-label={`Frames for step ${n}`} className="mt-2 space-y-1.5 pl-5">
      {shots.length === 0 ? (
        <p className="text-xs text-muted-foreground">No frames for this step: its evidence was heard or typed, not seen.</p>
      ) : (
        <>
          {shown.length > 0 && (
            <ul className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-2">
              {shown.map((s, i) => {
                const what = `frame ${i + 1} of step ${n}`
                return (
                  <li key={s.ref} className="space-y-1">
                    <FrameThumb momentRef={s.ref} app={s.app} ts={s.timestamp} label={what} />
                    <div className="flex items-center gap-0.5">
                      <Button
                        type="button"
                        size="icon-xs"
                        variant="ghost"
                        disabled={!online || i === 0}
                        onClick={() => move(i, -1)}
                        aria-label={`Move ${what} earlier`}
                        title="Move earlier"
                      >
                        <ArrowLeft aria-hidden />
                      </Button>
                      <Button
                        type="button"
                        size="icon-xs"
                        variant="ghost"
                        disabled={!online || i === shown.length - 1}
                        onClick={() => move(i, 1)}
                        aria-label={`Move ${what} later`}
                        title="Move later"
                      >
                        <ArrowRight aria-hidden />
                      </Button>
                      <Button
                        type="button"
                        size="icon-xs"
                        variant="ghost"
                        disabled={!online}
                        onClick={() => hide(s.ref)}
                        aria-label={`Hide ${what}`}
                        title="Hide"
                      >
                        <EyeOff aria-hidden />
                      </Button>
                      <span className="ml-auto truncate font-mono text-xs text-muted-foreground">{s.app}</span>
                    </div>
                  </li>
                )
              })}
            </ul>
          )}
          {hiddenHere > 0 && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>
                {hiddenHere === 1 ? "1 frame hidden" : `${hiddenHere} frames hidden`} by you
                {shown.length === 0 ? ", so this step shows none" : ""}.
              </span>
              <Button type="button" size="xs" variant="outline" disabled={!online} onClick={showAll}>
                <Eye aria-hidden /> Show {hiddenHere === 1 ? "it" : "them"}
              </Button>
            </div>
          )}
          {index === firstFramed && <FramesNote />}
        </>
      )}
    </section>
  )
}
