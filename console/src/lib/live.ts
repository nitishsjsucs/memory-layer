// What changed in memoryd, as topics. Data hooks subscribe (`useAsync(..., { refreshOn })`) and refetch in the background
// when one of their topics is invalidated.
//
// Today the topics are derived by diffing the polled /v1/status (lib/app-data.tsx). The names follow memoryd's event
// kinds (memoryd/events.py), so a server-sent event stream can call `invalidate(event.kind)` directly and most polling
// can go. `agents` and `policy` are the console's own, read from status counters.

export type Topic =
  | "ingest" // new moments were added (or merged into)
  | "forget" // moments were removed: Forget, a new exclusion, a compaction
  | "receipt" // a receipt was written
  | "consent" // a consent request was created, decided or expired
  | "pause" // the pause switch changed
  | "catalog" // the workflow catalog changed
  | "routine" // one of memoryd's own agents changed state
  | "agents" // an agent was connected or revoked
  | "policy" // the policy file changed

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

export const ALL_TOPICS: readonly Topic[] = ["ingest", "forget", "receipt", "consent", "pause", "catalog", "routine", "agents", "policy"]
