// Shared state both windows use: memoryd's status, pending consent, agents and policy.
//
// The provider fetches; components read through selector hooks, so each one redraws only when the part it reads
// changed (the status changes on every poll, if only its CPU figures). Actions live outside React state: calling one
// subscribes a component to nothing.
//
// It also opens the window's event stream (lib/live.ts). While the stream is live, changes arrive as events and the
// status is polled only as a safety net; while it is down, the status is polled every 3 s and diffed into topics.

import { useCallback, useEffect, useRef, useSyncExternalStore, type ReactNode } from "react"
import { toast } from "sonner"
import {
  api,
  ApiError,
  memoryVersion,
  toApiError,
  type Agent,
  type ClientKind,
  type Consent,
  type Policy,
  type PolicyState,
  type Status,
} from "./api"
import { shallowEqual } from "./equal"
import { ALL_TOPICS, invalidate, retryLiveNow, startLive, takeAnnounced, useLiveState, type Topic } from "./live"
import { useAsync } from "./use-async"

/** One fetched list or document, as views need it to draw loading, error and stale states. */
export interface Slice<T> {
  data: T | null
  error: ApiError | null
  loading: boolean
  stale: boolean
}

export interface AppState {
  status: Status | null
  /** Set when the last status poll failed: memoryd is down or refused the token. */
  error: ApiError | null
  /** True until the first status poll answers. */
  booting: boolean
  pending: Slice<Consent[]>
  agents: Slice<Agent[]>
  /** The id prefixes memoryd reserves for its own agents, from GET /v1/agents (empty until it answers). */
  ownPrefixes: string[]
  policy: Slice<Policy>
}

const EMPTY: Slice<never> = { data: null, error: null, loading: true, stale: false }

/* ------------------------------------------------------------------ store */

const NO_PREFIXES: string[] = []

let state: AppState = { status: null, error: null, booting: true, pending: EMPTY, agents: EMPTY, ownPrefixes: NO_PREFIXES, policy: EMPTY }
const listeners = new Set<() => void>()
const reloaders = new Set<() => void>()

/** Publishes a new state, keeping every part that did not change as the same object. */
function setState(next: AppState) {
  const merged: AppState = {
    ...next,
    pending: shallowEqual(next.pending, state.pending) ? state.pending : next.pending,
    agents: shallowEqual(next.agents, state.agents) ? state.agents : next.agents,
    ownPrefixes: next.ownPrefixes.join(" ") === state.ownPrefixes.join(" ") ? state.ownPrefixes : next.ownPrefixes,
    policy: shallowEqual(next.policy, state.policy) ? state.policy : next.policy,
  }
  if (shallowEqual(merged, state)) return
  state = merged
  listeners.forEach((l) => l())
}

function subscribe(cb: () => void) {
  listeners.add(cb)
  return () => listeners.delete(cb)
}

/** The current shared state, for code outside React (the guided demo's steps). */
export function getAppState(): AppState {
  return state
}

/** Fetch status, pending consent and agents again now. */
export function refreshAppData(): void {
  reloaders.forEach((r) => r())
}

/**
 * Reads one part of the shared state. The component redraws only when `select` returns something different
 * (by `equal`, default Object.is). Return a primitive or an object compared with shallowEqual.
 * `select` must read only the state, not props: it is re-run when the state changes, not when the component redraws.
 */
export function useAppState<T>(select: (s: AppState) => T, equal: (a: T, b: T) => boolean = Object.is): T {
  const selectRef = useRef(select)
  selectRef.current = select
  const cache = useRef<{ s: AppState; v: T } | null>(null)
  const get = useCallback(() => {
    const c = cache.current
    if (c && c.s === state) return c.v
    const v = selectRef.current(state)
    if (c && equal(c.v, v)) {
      cache.current = { s: state, v: c.v }
      return c.v
    }
    cache.current = { s: state, v }
    return v
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  return useSyncExternalStore(subscribe, get, get)
}

/* ------------------------------------------------------------------ hooks */

export interface Connection {
  /** memoryd answered the last status poll. */
  online: boolean
  error: ApiError | null
  booting: boolean
}

/** Whether memoryd is reachable. Changes rarely, unlike the status itself. */
export function useConnection(): Connection {
  return useAppState((s) => ({ online: !!s.status && !s.error, error: s.error, booting: s.booting }), shallowEqual)
}

/** The whole status. It changes on every poll; prefer `useAppState` with a selector for one field. */
export function useStatus(): Status | null {
  return useAppState((s) => s.status)
}

export function usePending(): Slice<Consent[]> {
  return useAppState((s) => s.pending)
}

export function useAgents(): Slice<Agent[]> {
  return useAppState((s) => s.agents)
}

export function usePolicy(): Policy | null {
  return useAppState((s) => s.policy.data)
}

/**
 * The policy file's state while it is invalid (memoryd is locked), else null. From the status, which refetches on
 * memoryd's `policy` event: the banner and Home's note appear and clear without a reload.
 */
export function useLocked(): PolicyState | null {
  return useAppState((s) => (s.status && !s.error && s.status.policy.valid === false ? s.status.policy : null), shallowEqual)
}

const NO_AGENTS: Agent[] = []

/** The id prefixes of Memory Layer's own agents, as memoryd states them. */
export function useOwnPrefixes(): string[] {
  return useAppState((s) => s.ownPrefixes)
}

/** An agent's display name from its id (the id itself when unknown). Stable while the agent list is. */
export function useAgentName(): (id: string | null | undefined) => string {
  const list = useAppState((s) => s.agents.data ?? NO_AGENTS)
  return useCallback((id) => (id ? (list.find((a) => a.id === id)?.name ?? id) : "—"), [list])
}

/**
 * Whose a client id is, by memoryd's own rule (each agent's `kind`): an outside agent, one of Memory Layer's own, or the
 * owner's own action. An id memoryd does not list (a bad token's "unknown") counts as an outside agent.
 */
export function useClientKind(): (id: string | null | undefined) => ClientKind {
  const list = useAppState((s) => s.agents.data ?? NO_AGENTS)
  return useCallback((id) => (id === "owner" ? "owner" : (list.find((a) => a.id === id)?.kind ?? "agent")), [list])
}

/* ------------------------------------------------------------------ fetching */

/** The status poll while the event stream is down: the fast fallback. */
export const POLL_MS = 3000
/**
 * The status poll while the stream is live: a safety net for what memoryd does not announce as events (capture health,
 * CPU figures, an agent connected from the command line, a policy file reload, ingest passes that added nothing).
 */
export const SAFETY_NET_MS = 30_000
/** Events that move a status figure: the status refetches on them, so the counts on screen follow at once. */
const STATUS_TOPICS: readonly Topic[] = ["ingest", "forget", "consent", "pause", "catalog", "routine", "policy"]

/** What a new status says changed since the last one, as invalidation topics (lib/live.ts). */
function changedTopics(prev: Status | null, next: Status, reconnected: boolean): Topic[] {
  if (reconnected) return [...ALL_TOPICS]
  if (!prev) return [] // the first answer: everything is loading anyway
  const out: Topic[] = []
  if (memoryVersion(prev) !== memoryVersion(next)) {
    out.push("ingest")
    if (next.index.moments < prev.index.moments || next.index.first !== prev.index.first) out.push("forget")
  }
  if (prev.receipts !== next.receipts) out.push("receipt")
  if (prev.consent_pending !== next.consent_pending) out.push("consent")
  if (prev.paused !== next.paused || prev.paused_until !== next.paused_until) out.push("pause")
  const [p, q] = [prev.policy, next.policy]
  if (p.sha256 !== q.sha256 || p.valid !== q.valid || p.error !== q.error) out.push("policy")
  if (prev.agents !== next.agents) out.push("agents")
  // The catalog's revision rides on the status, so catalog views refetch when it moves instead of polling the catalog.
  if (prev.workflows?.revision !== next.workflows?.revision) out.push("catalog")
  if (prev.workflows?.running !== next.workflows?.running) out.push("routine")
  return out
}

function slice<T>(a: { data: T | null; error: ApiError | null; loading: boolean; stale: boolean }): Slice<T> {
  return { data: a.data, error: a.error, loading: a.loading, stale: a.stale }
}

/** Opens the event stream, polls /v1/status, and refetches the rest only when an event or the status says it changed. */
export function AppDataProvider({ children }: { children: ReactNode }) {
  useEffect(() => startLive(), [])
  const live = useLiveState() === "live"
  const status = useAsync(() => api.status(), [], {
    intervalMs: live ? SAFETY_NET_MS : POLL_MS,
    refreshOn: STATUS_TOPICS,
  })
  const online = !!status.data && !status.error
  const pending = useAsync(() => api.consent("pending").then((d) => d.consent), [], {
    enabled: online,
    refreshOn: ["consent", "receipt"],
  })
  // Temporary grants run out by the clock, with nothing in the status to say so: check now and then as well.
  const agents = useAsync(() => api.agents(), [], {
    enabled: online,
    intervalMs: 30_000,
    refreshOn: ["agents", "receipt", "consent"],
  })
  const policy = useAsync(() => api.policy(), [], { enabled: online, refreshOn: ["policy"] })

  const prevStatus = useRef<Status | null>(null)
  const wasOffline = useRef(false)
  useEffect(() => {
    const s = status.data
    if (status.error) {
      wasOffline.current = true
      return
    }
    if (!s || s === prevStatus.current) return
    if (wasOffline.current) retryLiveNow()
    // What the stream already announced was refetched then; a Forget's event covers the memory version it moved too.
    const covered = takeAnnounced()
    if (covered.has("forget")) covered.add("ingest")
    const topics = changedTopics(prevStatus.current, s, wasOffline.current).filter((t) => !covered.has(t))
    prevStatus.current = s
    wasOffline.current = false
    if (topics.length) invalidate(...topics)
  }, [status.data, status.error])

  // A timed pause ends by the clock, which memoryd announces with no event: look again when it should have ended.
  const until = status.data?.paused_until ?? null
  const { reload: rs } = status
  useEffect(() => {
    const ms = until ? Date.parse(until) - Date.now() + 1_000 : NaN
    if (!(ms > 0)) return
    const t = window.setTimeout(rs, Math.min(ms, 2 ** 31 - 1))
    return () => window.clearTimeout(t)
  }, [until, rs])

  useEffect(() => {
    setState({
      status: status.data,
      error: status.error,
      booting: !status.data && !status.error,
      pending: slice(pending),
      agents: slice({ ...agents, data: agents.data?.agents ?? null }),
      ownPrefixes: agents.data?.own_prefixes ?? NO_PREFIXES,
      policy: slice(policy),
    })
  })

  const { reload: rp } = pending
  const { reload: ra } = agents
  useEffect(() => {
    const all = () => {
      rs()
      rp()
      ra()
    }
    reloaders.add(all)
    return () => {
      reloaders.delete(all)
    }
  }, [rs, rp, ra])

  return children
}

/* ------------------------------------------------------------------ actions */

/**
 * Runs a change against memoryd: shows a toast on failure (and on success if given), then refreshes shared state.
 * Returns the answer, or undefined when it failed.
 */
export async function runAction<T>(fn: () => Promise<T>, success?: string | ((r: T) => string)): Promise<T | undefined> {
  try {
    const r = await fn()
    if (success) toast.success(typeof success === "function" ? success(r) : success)
    return r
  } catch (e) {
    toast.error(errorText(toApiError(e)))
    return undefined
  } finally {
    refreshAppData()
  }
}

/** `runAction`, for components. Subscribes to nothing. */
export function useAction(): typeof runAction {
  return runAction
}

export function errorText(e: ApiError): string {
  switch (e.kind) {
    case "unreachable":
      return "memoryd is not reachable."
    case "unauthorized":
      return "memoryd rejected the console token."
    case "not_found":
      return `Not found: ${e.message}`
    default:
      return e.message
  }
}
