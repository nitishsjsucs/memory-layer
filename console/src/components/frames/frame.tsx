// One frame (the screenshot behind a moment): its states, its thumbnail and the enlarged view.
//
// The pixels live in a blob URL for as long as the component shows them and are revoked when it unmounts, when the
// reference changes, and whenever memoryd reports that moments were removed (Forget, a new exclusion): the frame is
// then asked for again, and a moment memory no longer holds comes back as "no_moment". Nothing is stored.
import { useEffect, useRef, useState, type ReactNode, type RefObject } from "react"
import { Clock, EyeOff, ImageOff, Lock, Maximize2, RotateCw } from "lucide-react"
import { FrameError, hasFrame, loadFrame, THUMB_WIDTH, type FrameCode } from "@/lib/api/frames"
import { fmtWhen } from "@/lib/format"
import { onInvalidate } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog"

export type FrameState =
  | { state: "idle" }
  | { state: "loading" }
  | { state: "ready"; url: string }
  | { state: "none" }
  | { state: "error"; code: FrameCode; message: string }

const PENDING_RETRY_MS = 15_000
const PENDING_RETRIES = 8

/** Loads one frame while `enabled`. Retries on its own while the capture service is still checking it. */
export function useFrame(ref: string | null | undefined, width: number | null, enabled = true): FrameState & { retry: () => void } {
  const [attempt, setAttempt] = useState(0)
  const [st, setSt] = useState<FrameState>({ state: "idle" })
  const pendingTries = useRef(0)

  // Moments were removed somewhere: drop what is shown and ask again (a forgotten moment's frame is then refused).
  useEffect(() => onInvalidate(["forget", "policy"], () => setAttempt((a) => a + 1)), [])

  useEffect(() => {
    if (!hasFrame(ref)) {
      setSt({ state: "none" })
      return
    }
    if (!enabled) {
      setSt({ state: "idle" })
      return
    }
    const ctrl = new AbortController()
    let url: string | null = null
    let timer: number | undefined
    setSt({ state: "loading" })
    loadFrame(ref, width, ctrl.signal)
      .then((blob) => {
        url = URL.createObjectURL(blob)
        pendingTries.current = 0
        setSt({ state: "ready", url })
      })
      .catch((e: unknown) => {
        if (ctrl.signal.aborted) return
        const fe = e instanceof FrameError ? e : new FrameError("capture_error", e instanceof Error ? e.message : String(e))
        setSt({ state: "error", code: fe.code, message: fe.message })
        if (fe.code === "privacy_pending" && pendingTries.current < PENDING_RETRIES) {
          pendingTries.current += 1
          timer = window.setTimeout(() => setAttempt((a) => a + 1), PENDING_RETRY_MS)
        }
      })
    return () => {
      ctrl.abort()
      window.clearTimeout(timer)
      if (url) URL.revokeObjectURL(url)
    }
  }, [ref, width, enabled, attempt])

  return { ...st, retry: () => setAttempt((a) => a + 1) }
}

/** True once the element has been on screen: thumbnails further down load only when reached. */
export function useSeen<T extends Element>(): [RefObject<T | null>, boolean] {
  const el = useRef<T>(null)
  const [seen, setSeen] = useState(false)
  useEffect(() => {
    if (seen || !el.current) return
    if (typeof IntersectionObserver === "undefined") return setSeen(true)
    const io = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && setSeen(true), { rootMargin: "200px" })
    io.observe(el.current)
    return () => io.disconnect()
  }, [seen])
  return [el, seen]
}

/** Alternative text: where and when, never what the screen said. */
export function frameAlt(app: string | null | undefined, ts: string): string {
  return `Screen in ${app || "an app"}, ${fmtWhen(ts)}`
}

const WHY: Record<FrameCode, string> = {
  no_moment: "Memory no longer holds this moment, so its frame is not shown.",
  no_frame: "No frame for this moment: it was heard or typed, not seen.",
  frame_unavailable: "The capture service no longer has this frame.",
  frame_mismatch: "The capture service's frame with this number is from another time, so it is not shown.",
  privacy_pending: "Still being checked for private content.",
  capture_error: "Couldn't load the frame from the capture service.",
  bad_ref: "Not a moment memoryd knows.",
  bad_width: "Couldn't load the frame.",
  unreachable: "memoryd is not reachable.",
  unauthorized: "memoryd rejected the console token.",
  bad_image: "memoryd sent something that is not an image.",
}

const RETRYABLE = new Set<FrameCode>(["privacy_pending", "capture_error", "unreachable", "unauthorized", "bad_image"])

/** What stands in for a frame that is not shown: one sentence, and a way to try again when that could help. */
export function FrameStateBox({ st, className, compact }: { st: ReturnType<typeof useFrame>; className?: string; compact?: boolean }) {
  if (st.state === "ready") return null
  let icon: ReactNode = <ImageOff className="size-4" aria-hidden />
  let text = "Frame not loaded yet."
  let retry = false
  if (st.state === "loading" || st.state === "idle") {
    return <div role="status" aria-label="Loading the frame" className={cn("animate-pulse rounded-md bg-muted", className)} />
  }
  if (st.state === "none") text = WHY.no_frame
  if (st.state === "error") {
    text = WHY[st.code] ?? WHY.capture_error
    retry = RETRYABLE.has(st.code)
    if (st.code === "privacy_pending") icon = <Clock className="size-4" aria-hidden />
    if (st.code === "no_moment") icon = <EyeOff className="size-4" aria-hidden />
  }
  return (
    <div
      role="status"
      className={cn(
        "flex flex-col items-center justify-center gap-1.5 rounded-md border border-dashed bg-muted/40 p-2 text-center text-xs text-muted-foreground",
        className,
      )}
    >
      {!compact && icon}
      <span>{text}</span>
      {retry && (
        <Button type="button" size="xs" variant="outline" onClick={st.retry}>
          <RotateCw aria-hidden /> {st.state === "error" && st.code === "privacy_pending" ? "Check again" : "Try again"}
        </Button>
      )}
    </div>
  )
}

/** A thumbnail that opens the enlarged view; or, until it can, the reason it is not shown. */
export function FrameThumb({
  momentRef,
  app,
  ts,
  label,
  className,
  enabled = true,
}: {
  momentRef: string
  app: string | null | undefined
  ts: string
  /** What the frame is, in words, e.g. "frame 2 of step 3". */
  label: string
  className?: string
  enabled?: boolean
}) {
  const [box, seen] = useSeen<HTMLDivElement>()
  const st = useFrame(momentRef, THUMB_WIDTH, enabled && seen)
  const [open, setOpen] = useState(false)
  const alt = frameAlt(app, ts)
  return (
    <div ref={box} className={cn("aspect-[16/10] w-full", className)}>
      <Dialog open={open} onOpenChange={setOpen}>
        {st.state === "ready" ? (
          <DialogTrigger asChild>
            <button
              type="button"
              aria-label={`Enlarge ${label}: ${alt}`}
              className="group relative block size-full overflow-hidden rounded-md border bg-muted outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
            >
              <img src={st.url} alt={alt} draggable={false} className="size-full object-cover object-top" />
              <span className="absolute right-1 bottom-1 inline-flex items-center gap-1 rounded bg-background/90 px-1.5 py-0.5 text-xs font-medium shadow-xs">
                <Maximize2 className="size-3" aria-hidden /> Enlarge
              </span>
            </button>
          </DialogTrigger>
        ) : (
          <FrameStateBox st={st} className="size-full" />
        )}
        <FrameDialog momentRef={momentRef} app={app} ts={ts} label={label} open={open} />
      </Dialog>
    </div>
  )
}

type Zoom = "fit" | 1 | 2

/** The frame at full size: Fit, 100% or 200%, scrollable with the keyboard. Loads the full image only while open. */
function FrameDialog({
  momentRef,
  app,
  ts,
  label,
  open,
}: {
  momentRef: string
  app: string | null | undefined
  ts: string
  label: string
  open: boolean
}) {
  const st = useFrame(momentRef, null, open)
  const [zoom, setZoom] = useState<Zoom>("fit")
  const [natural, setNatural] = useState(0)
  useEffect(() => {
    if (!open) setZoom("fit")
  }, [open])
  const alt = frameAlt(app, ts)
  return (
    <DialogContent className="flex max-h-[92vh] flex-col gap-3 sm:max-w-[min(92vw,1400px)]">
      <DialogHeader>
        <DialogTitle className="text-[14px]">{label[0].toUpperCase() + label.slice(1)}</DialogTitle>
        <DialogDescription className="text-xs">
          {alt}. <FramesNoteText />
        </DialogDescription>
      </DialogHeader>
      <div role="group" aria-label="Zoom" className="flex items-center gap-1">
        {(["fit", 1, 2] as Zoom[]).map((z) => (
          <Button
            key={String(z)}
            type="button"
            size="xs"
            variant={zoom === z ? "secondary" : "outline"}
            aria-pressed={zoom === z}
            disabled={z !== "fit" && !natural}
            onClick={() => setZoom(z)}
          >
            {z === "fit" ? "Fit" : `${z * 100}%`}
          </Button>
        ))}
      </div>
      <div
        tabIndex={0}
        role="region"
        aria-label={`${alt}, ${zoom === "fit" ? "fitted to the window" : `at ${Number(zoom) * 100}%`}`}
        className="min-h-0 flex-1 overflow-auto rounded-md border bg-muted/40 outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50"
      >
        {st.state === "ready" ? (
          <img
            src={st.url}
            alt={alt}
            draggable={false}
            onLoad={(e) => setNatural(e.currentTarget.naturalWidth)}
            style={zoom === "fit" || !natural ? undefined : { width: natural * zoom, maxWidth: "none" }}
            className={cn(zoom === "fit" && "mx-auto max-h-[72vh] w-auto max-w-full object-contain")}
          />
        ) : (
          <FrameStateBox st={st} className="h-64" />
        )}
      </div>
    </DialogContent>
  )
}

export function FramesNoteText() {
  return <>Frames are shown only here, to you. memoryd never sends them to an agent or a model, and never shares them.</>
}

/** Said once, next to the first frame on a screen. */
export function FramesNote({ className }: { className?: string }) {
  return (
    <p className={cn("flex items-start gap-1.5 text-xs text-muted-foreground", className)}>
      <Lock className="mt-px size-3 shrink-0" aria-hidden />
      <span>
        <FramesNoteText />
      </span>
    </p>
  )
}
