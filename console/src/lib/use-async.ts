import { useCallback, useEffect, useRef, useState } from "react"
import { ApiError, toApiError } from "./api"
import { replaceEqualDeep } from "./equal"
import { onInvalidate, type Topic } from "./live"

export interface AsyncState<T> {
  data: T | null
  error: ApiError | null
  /** Nothing for the current inputs has arrived yet (the first load, or the inputs changed). */
  loading: boolean
  /** `data` was fetched for the current inputs (it may still be stale if the last refresh failed). */
  current: boolean
  /** What `data` shows is not current: it is from earlier inputs while new ones load, or the last refresh failed. */
  stale: boolean
  /** When `data` was last confirmed by memoryd (ms since epoch). */
  updatedAt: number | null
  /** Fetch again in the background: no loading state, and `data` changes only if the answer did. */
  reload: () => void
}

export interface AsyncOptions {
  /** When false, nothing is fetched; the last data stays (and reads as stale if the inputs moved on). */
  enabled?: boolean
  /** Refetch in the background every this many ms while the window is visible. */
  intervalMs?: number
  /** Refetch in the background when one of these topics is invalidated (lib/live.ts). */
  refreshOn?: readonly Topic[]
}

interface Held<T> {
  data: T | null
  /** The inputs `data` was fetched for. */
  dataKey: string | null
  error: ApiError | null
  /** The inputs `error` happened for. */
  errorKey: string | null
}

/** Keeps one error object while the failure stays the same, so a component that shows it doesn't redraw every poll. */
function sameError(a: ApiError | null, b: ApiError): boolean {
  return !!a && a.kind === b.kind && a.status === b.status && a.message === b.message && a.tokenMissing === b.tokenMissing
}

/**
 * Loads `fn` for the current `deps` and keeps it current.
 *
 * - Changing `deps` is a foreground load: `loading` until the answer arrives, the previous data shown as `stale`.
 * - Polls, topic invalidations and `reload()` are background refreshes: nothing dims, and an identical answer keeps
 *   the very same data object (structural sharing), so nothing downstream redraws.
 * - Answers that arrive after a newer request started are ignored; a failed refresh keeps the last good data.
 * - `fn` receives the data already held for these inputs, so it can fetch only what changed.
 */
export function useAsync<T>(
  fn: (ctx: { previous: T | null }) => Promise<T>,
  deps: readonly unknown[],
  opts: AsyncOptions = {},
): AsyncState<T> {
  const { intervalMs, enabled = true, refreshOn } = opts
  const key = JSON.stringify(deps)
  const [held, setHeld] = useState<Held<T>>({ data: null, dataKey: null, error: null, errorKey: null })

  const fnRef = useRef(fn)
  fnRef.current = fn
  const keyRef = useRef(key)
  keyRef.current = key
  const heldRef = useRef(held)
  heldRef.current = held
  const updatedAt = useRef<number | null>(null)
  const seq = useRef(0)
  const inFlight = useRef<{ key: string; again: boolean } | null>(null)

  const run = useCallback((foreground: boolean) => {
    const k = keyRef.current
    // One background request at a time per input; a refresh asked for meanwhile runs once it answers.
    if (!foreground && inFlight.current?.key === k) {
      inFlight.current.again = true
      return
    }
    const my = ++seq.current
    const flight = { key: k, again: false }
    inFlight.current = flight
    const h0 = heldRef.current
    const previous = h0.dataKey === k ? h0.data : null
    fnRef
      .current({ previous })
      .then((d) => {
        if (my !== seq.current) return
        updatedAt.current = Date.now()
        setHeld((h) => {
          const data = replaceEqualDeep(h.data, d)
          if (data === h.data && h.dataKey === k && h.error === null) return h
          return { data, dataKey: k, error: null, errorKey: null }
        })
      })
      .catch((e: unknown) => {
        if (my !== seq.current) return
        const err = toApiError(e)
        setHeld((h) => (h.errorKey === k && sameError(h.error, err) ? h : { ...h, error: err, errorKey: k }))
      })
      .finally(() => {
        if (inFlight.current !== flight) return
        inFlight.current = null
        if (flight.again && flight.key === keyRef.current) run(false)
      })
  }, [])

  // Foreground: the inputs changed (or fetching was switched on).
  useEffect(() => {
    if (enabled) run(true)
  }, [key, enabled, run])

  // Background: polling, paused while the window is hidden and caught up when it shows again.
  useEffect(() => {
    if (!enabled || !intervalMs) return
    const tick = () => {
      if (document.visibilityState !== "hidden") run(false)
    }
    const t = window.setInterval(tick, intervalMs)
    document.addEventListener("visibilitychange", tick)
    return () => {
      window.clearInterval(t)
      document.removeEventListener("visibilitychange", tick)
    }
  }, [enabled, intervalMs, run])

  // Background: something this data depends on changed in memoryd.
  const topics = refreshOn?.join(",") ?? ""
  useEffect(() => {
    if (!enabled || !topics) return
    return onInvalidate(topics.split(",") as Topic[], () => run(false))
  }, [enabled, topics, run])

  const reload = useCallback(() => run(false), [run])
  const current = held.dataKey === key
  const error = held.errorKey === key ? held.error : null
  return {
    data: held.data,
    error,
    loading: enabled && !current && !error,
    current: held.data !== null && current,
    stale: held.data !== null && (!current || error !== null),
    updatedAt: updatedAt.current,
    reload,
  }
}
