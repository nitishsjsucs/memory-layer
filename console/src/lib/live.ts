// What changed in memoryd, as topics. Data hooks subscribe (`useAsync(..., { refreshOn })`) and refetch in the background
// when one of their topics is invalidated.
//
// The topics come from memoryd's event stream (GET /v1/events, below): each event invalidates the topic of its kind
// (memoryd/events.py). `agents` is the console's own: memoryd does not announce it, so lib/app-data.tsx derives it,
// and any change an event did not announce (a policy file reloaded while the stream was down), by diffing /v1/status.

import { useSyncExternalStore } from "react"
import { ApiError, openEventStream } from "./api/transport"

export type Topic =
  | "ingest" // new moments were added (or merged into)
  | "forget" // moments were removed: Forget, a new exclusion, a compaction
  | "receipt" // a receipt was written
  | "consent" // a consent request was created, decided or expired
  | "pause" // the pause switch changed
  | "catalog" // the workflow catalog changed
  | "routine" // one of memoryd's own agents changed state
  | "assistant" // the owner's assistant produced output
  | "team" // the team library, a roster or the owner's shared items changed
  | "agents" // an agent was connected or revoked (console's own, from the status)
  | "policy" // the policy file changed, became invalid (memoryd locked) or valid again

const subscribers = new Map<Topic, Set<() => void>>()
let queued: Set<() => void> | null = null

/** Tell every subscriber of these topics to refetch. Several topics at once call each subscriber once. */
export function invalidate(...topics: Topic[]): void {
  const due = queued ?? new Set<() => void>()
  for (const t of topics) subscribers.get(t)?.forEach((cb) => due.add(cb))
  if (queued || !due.size) return
  queued = due
  queueMicrotask(() => {
    const run = queued
    queued = null
    run?.forEach((cb) => cb())
  })
}

export function onInvalidate(topics: readonly Topic[], cb: () => void): () => void {
  for (const t of topics) {
    let set = subscribers.get(t)
    if (!set) subscribers.set(t, (set = new Set()))
    set.add(cb)
  }
  return () => topics.forEach((t) => subscribers.get(t)?.delete(cb))
}

export const ALL_TOPICS: readonly Topic[] = [
  "ingest",
  "forget",
  "receipt",
  "consent",
  "pause",
  "catalog",
  "routine",
  "assistant",
  "team",
  "agents",
  "policy",
]

/* ------------------------------------------------------------------ the event stream */
//
// One connection per window. Each event invalidates its topic. Every (re)connect treats everything as stale once: the
// stream's first frame (`hello`) invalidates all topics, since what changed before it is unknown to this window.
// While the stream is not live, lib/app-data.tsx polls fast; while it is, polling is only a slow safety net.

/** `live`: events arrive as memoryd publishes them. `connecting`: the first attempt. `down`: lost, retrying. */
export type LiveState = "connecting" | "live" | "down"

const EVENT_TOPICS = new Set<string>(["ingest", "forget", "receipt", "consent", "pause", "catalog", "routine", "assistant", "team", "policy"])
const RETRY_MIN_MS = 1_000
const RETRY_MAX_MS = 10_000
const BATCH_MS = 250 // events closer together than this invalidate together: a burst of agent calls refetches once
const QUIET_BEFORE_HELLO_MS = 40_000

let live: LiveState = "connecting"
const liveListeners = new Set<() => void>()
let announced = new Set<Topic>()
let batch: Set<Topic> | null = null
let whileHidden = new Set<Topic>()

function setLive(next: LiveState) {
  if (next === live) return
  live = next
  liveListeners.forEach((l) => l())
}

export function getLiveState(): LiveState {
  return live
}

function subscribeLive(cb: () => void) {
  liveListeners.add(cb)
  return () => {
    liveListeners.delete(cb)
  }
}

/** Whether updates are live, for the status bar and for picking a polling rate. */
export function useLiveState(): LiveState {
  return useSyncExternalStore(subscribeLive, getLiveState, getLiveState)
}

/**
 * The topics events announced since the last call. The status diff (lib/app-data.tsx) leaves these out, so a change the
 * stream already announced does not refetch twice when the status catches up with it.
 */
export function takeAnnounced(): Set<Topic> {
  const a = announced
  announced = new Set()
  return a
}

/** Invalidates soon, in one go per burst; a hidden window waits until it is shown, so it refetches once, not per event. */
function announce(topics: Iterable<Topic>) {
  for (const t of topics) announced.add(t)
  if (!batch) {
    batch = new Set()
    window.setTimeout(() => {
      const b = batch
      batch = null
      if (!b) return
      if (document.visibilityState === "hidden") b.forEach((t) => whileHidden.add(t))
      else invalidate(...b)
    }, BATCH_MS)
  }
  for (const t of topics) batch.add(t)
}

if (typeof document !== "undefined") {
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden" || !whileHidden.size) return
    const t = [...whileHidden]
    whileHidden = new Set()
    invalidate(...t)
  })
}

interface Frame {
  event: string
  data: string
  id: string | null
}

/** Reads text/event-stream frames until the body ends. Comment lines (the keep-alive) only count as bytes. */
async function readFrames(body: ReadableStream<Uint8Array>, onFrame: (f: Frame) => void, onBytes: () => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buf = ""
  let event = ""
  let data: string[] = []
  let id: string | null = null
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) return
      onBytes()
      buf += decoder.decode(value, { stream: true })
      let nl: number
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).replace(/\r$/, "")
        buf = buf.slice(nl + 1)
        if (line === "") {
          if (event || data.length) onFrame({ event: event || "message", data: data.join("\n"), id })
          event = ""
          data = []
          id = null
          continue
        }
        if (line.startsWith(":")) continue
        const c = line.indexOf(":")
        const field = c < 0 ? line : line.slice(0, c)
        const v = c < 0 ? "" : line.slice(c + 1).replace(/^ /, "")
        if (field === "event") event = v
        else if (field === "data") data.push(v)
        else if (field === "id") id = v
        // `retry` is memoryd's hint for EventSource; this reader keeps its own backoff.
      }
    }
  } finally {
    reader.cancel().catch(() => {})
  }
}

let users = 0
let running: AbortController | null = null
let stopTimer: number | undefined
let lastId: string | null = null
let wake: (() => void) | null = null

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const done = () => {
      window.clearTimeout(t)
      signal.removeEventListener("abort", done)
      wake = null
      resolve()
    }
    const t = window.setTimeout(done, ms)
    signal.addEventListener("abort", done)
    wake = done
  })
}

async function connectLoop(signal: AbortSignal) {
  let delay = RETRY_MIN_MS
  while (!signal.aborted) {
    const conn = new AbortController()
    const stop = () => conn.abort()
    signal.addEventListener("abort", stop)
    let quietMs = QUIET_BEFORE_HELLO_MS
    let watchdog: number | undefined
    // No bytes for a few heartbeats: the connection is dead even if nothing said so (a sleeping laptop, a dropped socket).
    const fed = () => {
      window.clearTimeout(watchdog)
      watchdog = window.setTimeout(stop, quietMs)
    }
    let notFound = false
    try {
      const res = await openEventStream(lastId, conn.signal)
      fed()
      await readFrames(
        res.body!,
        (f) => {
          if (f.id) lastId = f.id
          if (f.event === "hello") {
            try {
              const hb = Number((JSON.parse(f.data) as { heartbeat_s?: unknown }).heartbeat_s)
              if (hb > 0) quietMs = Math.max(5_000, hb * 2_500)
            } catch {
              /* keep the default */
            }
            fed()
            delay = RETRY_MIN_MS
            setLive("live")
            announce(ALL_TOPICS)
          } else if (EVENT_TOPICS.has(f.event)) {
            announce([f.event as Topic])
          }
        },
        fed,
      )
      // The body ended: memoryd stopped or restarted. Reconnect with the last id.
    } catch (e) {
      // An older memoryd without the stream: keep polling, look again now and then.
      notFound = e instanceof ApiError && e.kind === "not_found"
    } finally {
      window.clearTimeout(watchdog)
      signal.removeEventListener("abort", stop)
    }
    if (signal.aborted) break
    setLive("down")
    await pause(notFound ? RETRY_MAX_MS : delay, signal)
    delay = Math.min(delay * 2, RETRY_MAX_MS)
  }
}

/**
 * Opens this window's event stream, once however many callers start it (AppDataProvider does). Returns the stop.
 * Stopping is deferred a tick, so a remount (React's StrictMode, a hot reload) keeps the one connection.
 */
export function startLive(): () => void {
  users++
  window.clearTimeout(stopTimer)
  if (!running) {
    running = new AbortController()
    void connectLoop(running.signal)
  }
  return () => {
    users--
    stopTimer = window.setTimeout(() => {
      if (users > 0 || !running) return
      running.abort()
      running = null
      setLive("connecting")
    }, 0)
  }
}

/** memoryd answered again: try the stream now rather than at the end of the current backoff. */
export function retryLiveNow(): void {
  wake?.()
}
