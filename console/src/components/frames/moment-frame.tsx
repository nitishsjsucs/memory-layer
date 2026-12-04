// The frame behind the moment selected in Memory: a thumbnail that enlarges, or why there is none.
import type { Moment } from "@/lib/api"
import { hasFrame } from "@/lib/api/frames"
import { FramesNote, FrameThumb } from "./frame"

export function MomentFrame({ moment }: { moment: Moment }) {
  if (!hasFrame(moment.ref)) {
    return (
      <p role="status" className="rounded-md border border-dashed bg-muted/40 px-3 py-2 text-xs text-muted-foreground">
        No frame for this moment: it was {moment.source === "audio" ? "heard" : "typed"}, not seen.
      </p>
    )
  }
  return (
    <section aria-label="Frame" className="space-y-1.5">
      <FrameThumb key={moment.ref} momentRef={moment.ref} app={moment.app} ts={moment.ts} label="the frame of this moment" />
      <FramesNote />
    </section>
  )
}
