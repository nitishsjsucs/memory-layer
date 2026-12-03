import { createContext, useCallback, useContext, useMemo, type ReactNode } from "react"
import { toast } from "sonner"
import { api, ApiError, type Agent, type Consent, type Policy, type Status } from "./api"
import { useAsync } from "./hooks"

/** Shared, polled state used by both the popover and the console. */
interface AppData {
  status: Status | null
  /** Set when the last status poll failed. */
  error: ApiError | null
  /** True until the first status poll answers. */
  booting: boolean
  pending: Consent[]
  agents: Agent[]
  policy: Policy | null
  agentName: (id: string | null | undefined) => string
  refresh: () => void
}

const Ctx = createContext<AppData | null>(null)

export const POLL_MS = 3000

export function AppDataProvider({ children }: { children: ReactNode }) {
  const status = useAsync(() => api.status(), [], { intervalMs: POLL_MS })
  const pending = useAsync(() => api.consent("pending"), [], { intervalMs: POLL_MS })

  const s = status.data
  const online = !!s && !status.error
  // Agents and policy change rarely: refetch them when the status counters say something moved.
  const agents = useAsync(() => api.agents(), [s?.agents, s?.receipts, s?.consent_pending, online], {
    enabled: online,
    intervalMs: 30_000,
  })
  const policy = useAsync(() => api.policy(), [s?.policy.sha256, online], { enabled: online })

  const { reload: rs } = status
  const { reload: rp } = pending
  const { reload: ra } = agents
  const refresh = useCallback(() => {
    rs()
    rp()
    ra()
  }, [rs, rp, ra])

  const agentList = useMemo(() => agents.data?.agents ?? [], [agents.data])
  const agentName = useCallback(
    (id: string | null | undefined) => {
      if (!id) return "—"
      return agentList.find((a) => a.id === id)?.name ?? id
    },
    [agentList],
  )

  const value = useMemo<AppData>(
    () => ({
      status: s,
      error: status.error,
      booting: !s && !status.error,
      pending: pending.data?.consent ?? [],
      agents: agentList,
      policy: policy.data,
      agentName,
      refresh,
    }),
    [s, status.error, pending.data, agentList, policy.data, agentName, refresh],
  )
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useAppData(): AppData {
  const v = useContext(Ctx)
  if (!v) throw new Error("useAppData must be used inside AppDataProvider")
  return v
}

/** Wraps a mutation: shows a toast on failure (and optionally on success), then refreshes polled state. */
export function useAction() {
  const { refresh } = useAppData()
  return useCallback(
    async <T,>(fn: () => Promise<T>, success?: string | ((r: T) => string)): Promise<T | undefined> => {
      try {
        const r = await fn()
        if (success) toast.success(typeof success === "function" ? success(r) : success)
        return r
      } catch (e) {
        const msg = e instanceof ApiError ? errorText(e) : String(e)
        toast.error(msg)
        return undefined
      } finally {
        refresh()
      }
    },
    [refresh],
  )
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
