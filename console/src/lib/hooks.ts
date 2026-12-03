import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react"
import { ApiError } from "./api"

export interface AsyncState<T> {
  data: T | null
  error: ApiError | null
  loading: boolean
  reload: () => void
}

function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e
  return new ApiError(0, "server", e instanceof Error ? e.message : String(e))
}

/**
 * Runs `fn` when `deps` change (and every `intervalMs` if given). Keeps the last good data while
 * reloading, and ignores responses that arrive after a newer request started.
 */
export function useAsync<T>(
  fn: () => Promise<T>,
  deps: unknown[],
  opts: { intervalMs?: number; enabled?: boolean } = {},
): AsyncState<T> {
  const { intervalMs, enabled = true } = opts
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<ApiError | null>(null)
  const [loading, setLoading] = useState<boolean>(enabled)
  const fnRef = useRef(fn)
  fnRef.current = fn
  const seq = useRef(0)
  const [tick, setTick] = useState(0)

  const run = useCallback(() => {
    const my = ++seq.current
    setLoading(true)
    fnRef
      .current()
      .then((d) => {
        if (my !== seq.current) return
        setData(d)
        setError(null)
      })
      .catch((e: unknown) => {
        if (my !== seq.current) return
        setError(toApiError(e))
      })
      .finally(() => {
        if (my === seq.current) setLoading(false)
      })
  }, [])

  useEffect(() => {
    if (!enabled) {
      setLoading(false)
      return
    }
    run()
    if (!intervalMs) return
    const t = window.setInterval(run, intervalMs)
    return () => window.clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, enabled, intervalMs, tick, run])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, loading, reload }
}

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms)
    return () => window.clearTimeout(t)
  }, [value, ms])
  return v
}

/** Re-renders every `ms` so relative times ("3 min ago") stay fresh. */
export function useNow(ms = 15_000): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(t)
  }, [ms])
  return now
}

/* ------------------------------------------------------------ hash routing */

export interface Route {
  path: string
  query: URLSearchParams
}

function readRoute(): Route {
  const raw = window.location.hash.replace(/^#/, "") || "/"
  const [path, q = ""] = raw.split("?")
  return { path: path || "/", query: new URLSearchParams(q) }
}

let routeCache = typeof window === "undefined" ? { path: "/", query: new URLSearchParams() } : readRoute()
let routeKey = typeof window === "undefined" ? "" : window.location.hash

function subscribeHash(cb: () => void) {
  window.addEventListener("hashchange", cb)
  return () => window.removeEventListener("hashchange", cb)
}

function getRoute(): Route {
  if (window.location.hash !== routeKey) {
    routeKey = window.location.hash
    routeCache = readRoute()
  }
  return routeCache
}

export function useRoute(): Route {
  return useSyncExternalStore(subscribeHash, getRoute, getRoute)
}

export function navigate(path: string, query?: Record<string, string | null | undefined>) {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(query ?? {})) if (v) sp.set(k, v)
  const s = sp.toString()
  window.location.hash = `#${path}${s ? `?${s}` : ""}`
}

/* ------------------------------------------------------------------ theme */

const mq = typeof window !== "undefined" ? window.matchMedia("(prefers-color-scheme: dark)") : null

function subscribeTheme(cb: () => void) {
  mq?.addEventListener("change", cb)
  return () => mq?.removeEventListener("change", cb)
}

export function applySystemTheme() {
  document.documentElement.classList.toggle("dark", !!mq?.matches)
}

/** Follows the OS light/dark setting. */
export function useSystemTheme(): "light" | "dark" {
  const dark = useSyncExternalStore(
    subscribeTheme,
    () => !!mq?.matches,
    () => false,
  )
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark)
  }, [dark])
  return dark ? "dark" : "light"
}
