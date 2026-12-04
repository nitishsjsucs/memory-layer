import { useEffect, useState, useSyncExternalStore } from "react"

export { useAsync, type AsyncOptions, type AsyncState } from "./use-async"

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
