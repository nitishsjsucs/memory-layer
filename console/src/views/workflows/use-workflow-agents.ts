import { useEffect, useRef, useState } from "react"
import { api, type WorkflowAgentsStatus } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { useAsync, type AsyncState } from "@/lib/hooks"
import { invalidate } from "@/lib/live"

const RUNNING_POLL_MS = 2_000
const IDLE_POLL_MS = 10_000

/**
 * Memory Layer's workflow agents, for the whole Workflows screen: polled every 2 s while they run, every 10 s otherwise.
 *
 * memoryd's /v1/status carries nothing about workflows yet, so this poll is also how the screen learns the catalog
 * changed: when `catalogRevision` moves, every catalog view on screen is told to refetch (topic "catalog"). With an
 * event stream, memoryd's "catalog" and "routine" events replace both.
 */
export function useWorkflowAgents(): AsyncState<WorkflowAgentsStatus> {
  const { online } = useConnection()
  const [fast, setFast] = useState(false)
  const state = useAsync(() => api.workflowAgents(), [], {
    enabled: online,
    intervalMs: fast ? RUNNING_POLL_MS : IDLE_POLL_MS,
    refreshOn: ["routine"],
  })
  const running = !!state.data?.running
  if (running !== fast) setFast(running)

  const revision = state.data?.catalogRevision
  const seen = useRef<number | undefined>(undefined)
  useEffect(() => {
    if (revision === undefined) return
    if (seen.current !== undefined && seen.current !== revision) invalidate("catalog")
    seen.current = revision
  }, [revision])

  return state
}
