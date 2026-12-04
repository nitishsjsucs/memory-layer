// Frames: the screenshot behind a moment, for the owner only (docs/control-api.md, "Frames").
//
// memoryd fetches a frame from the capture service on the owner's behalf and never gives one to an agent or a model.
// Here the pixels become a blob held in memory for as long as a component shows them (see components/frames); nothing
// is written to storage, and the browser is told not to cache them. At most three load at once.
import { ApiError, enc, request, requestRaw } from "./transport"
import type { CatalogWorkflow } from "./workflows"

/** Why a frame is not shown, as memoryd names it, plus the console's own `bad_image` (wrong type or too large). */
export type FrameCode =
  | "no_moment" // memory no longer holds the moment (forgotten, excluded, expired)
  | "no_frame" // heard or typed, not seen
  | "frame_unavailable" // the capture service no longer has it
  | "frame_mismatch" // the capture service's frame with this id is from another time
  | "privacy_pending" // still being checked for private content
  | "capture_error"
  | "bad_ref"
  | "bad_width"
  | "unreachable"
  | "unauthorized"
  | "bad_image"

export class FrameError extends Error {
  code: FrameCode
  constructor(code: FrameCode, message: string) {
    super(message)
    this.name = "FrameError"
    this.code = code
  }
}

/** The owner's choice of frames on a workflow's steps: references and order only, never pixels. */
export interface FrameLayout {
  order: string[]
  hidden: string[]
}

export type WithFrameLayout = CatalogWorkflow & { frameLayout?: FrameLayout | null }

const TYPES = new Set(["image/jpeg", "image/png", "image/webp", "image/svg+xml"])
const MAX_BYTES = 16 * 1024 * 1024
export const THUMB_WIDTH = 384

/** A screen moment's reference ("frame:12" or "ax:12"); audio and input moments have no frame. */
export function hasFrame(ref: string | null | undefined): ref is string {
  return !!ref && /^(frame|ax):\d+$/.test(ref)
}

/** The capture service's frame number behind a reference: "frame:12" and "ax:12" are the same picture. */
export function frameNumber(ref: string): string {
  return ref.slice(ref.indexOf(":") + 1)
}

/* ------------------------------------------------------------ at most three at once */

const MAX_ACTIVE = 3
let active = 0
const waiting: (() => void)[] = []

function acquire(signal: AbortSignal): Promise<() => void> {
  return new Promise((resolve, reject) => {
    const start = () => {
      signal.removeEventListener("abort", cancel)
      if (signal.aborted) return reject(signal.reason)
      active++
      let done = false
      resolve(() => {
        if (done) return
        done = true
        active--
        waiting.shift()?.()
      })
    }
    const cancel = () => {
      const i = waiting.indexOf(start)
      if (i >= 0) waiting.splice(i, 1)
      reject(signal.reason)
    }
    if (signal.aborted) return reject(signal.reason)
    signal.addEventListener("abort", cancel, { once: true })
    if (active < MAX_ACTIVE) start()
    else waiting.push(start)
  })
}

async function readCapped(res: Response, signal: AbortSignal): Promise<Uint8Array[]> {
  if (!res.body) throw new FrameError("bad_image", "memoryd sent no image")
  const reader = res.body.getReader()
  const chunks: Uint8Array[] = []
  let size = 0
  try {
    for (;;) {
      signal.throwIfAborted()
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > MAX_BYTES) throw new FrameError("bad_image", "The frame is larger than the console shows")
      chunks.push(value)
    }
  } finally {
    await reader.cancel().catch(() => {})
    reader.releaseLock()
  }
  if (!size) throw new FrameError("bad_image", "memoryd sent an empty frame")
  return chunks
}

/** One frame as a Blob: the thumbnail at `width` px, or the full image when width is null. */
export async function loadFrame(ref: string, width: number | null, signal: AbortSignal): Promise<Blob> {
  const release = await acquire(signal)
  try {
    const path = `/v1/frames/${enc(ref)}${width ? `/thumbnail?width=${width}` : ""}`
    let res: Response
    try {
      res = await requestRaw(path, signal)
    } catch (e) {
      if (e instanceof ApiError) throw new FrameError("unreachable", e.message)
      throw e
    }
    if (!res.ok) {
      const body = (await res.json().catch(() => null)) as { error?: string; code?: FrameCode } | null
      const code: FrameCode = body?.code ?? (res.status === 401 ? "unauthorized" : res.status >= 500 ? "capture_error" : "frame_unavailable")
      throw new FrameError(code, body?.error ?? `HTTP ${res.status}`)
    }
    const type = (res.headers.get("content-type") ?? "").split(";")[0].trim().toLowerCase()
    if (!TYPES.has(type) || Number(res.headers.get("content-length") ?? 0) > MAX_BYTES) {
      await res.body?.cancel().catch(() => {})
      throw new FrameError("bad_image", "memoryd sent something that is not an image")
    }
    return new Blob((await readCapped(res, signal)) as BlobPart[], { type })
  } finally {
    release()
  }
}

/* ------------------------------------------------------------ the owner's frame order on a workflow */

export const framesApi = {
  /** Saved through the owner-edit route, as references only. `null` clears it. */
  saveFrameLayout: (id: string, expectedRevision: number, layout: FrameLayout | null) =>
    request<{ workflow: WithFrameLayout }>("POST", `/v1/workflows/${enc(id)}/edit`, {
      expected_revision: expectedRevision,
      frame_layout: layout,
    }),
}
