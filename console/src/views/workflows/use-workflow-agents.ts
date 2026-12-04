import { useEffect, useRef, useState } from "react"
import { api, type WorkflowAgentsStatus } from "@/lib/api"
import { SAFETY_NET_MS, useConnection } from "@/lib/app-data"
import { useAsync, type AsyncState } from "@/lib/hooks"
import { invalidate, useLiveState, type Topic } from "@/lib/live"

/** Only while the event stream is down (lib/live.ts). */
const RUNNING_POLL_MS = 2_000
const IDLE_POLL_MS = 10_000

const IDLE_TOPICS: readonly Topic[] = ["routine", "catalog"]
// memoryd does not publish `routine` yet (the agents' own state changes, memoryd/workflows/agents.py). Until it does,
// a run shows its progress through the receipts its calls write: each agent call through the gate writes one.
const RUNNING_TOPICS: readonly Topic[] = ["routine", "catalog", "receipt"]

/**
 * Memory Layer's workflow agents, for the whole Workflows screen.
 *
 * While the event stream is live, this follows memoryd's events: `routine` (an agent changed state), `catalog` (a draft
 * was published or the catalog changed) and, during a run, `receipt`; a poll every 30 s is only a safety net. While the
 * stream is down it polls every 2 s while the agents run and every 10 s otherwise, and a moved `catalogRevision` tells
 * every catalog view on screen to refetch (topic "catalog"), as the event would have.
 */
export function useWorkflowAgents(): AsyncState<WorkflowAgentsStatus> {
  const { online } = useConnection()
  const live = useLiveState() === "live"
  const [fast, setFast] = useState(false)
  const state = useAsync(() => api.workflowAgents(), [], {
    enabled: online,
    intervalMs: live ? SAFETY_NET_MS : fast ? RUNNING_POLL_MS : IDLE_POLL_MS,
    refreshOn: fast ? RUNNING_TOPICS : IDLE_TOPICS,
  })
  const running = !!state.data?.running
  if (running !== fast) setFast(running)

  const revision = state.data?.catalogRevision
  const seen = useRef<number | undefined>(undefined)
  const liveRef = useRef(live)
  liveRef.current = live
  useEffect(() => {
    if (revision === undefined) return
    // While live, the `catalog` event has already told every catalog view.
    if (seen.current !== undefined && seen.current !== revision && !liveRef.current) invalidate("catalog")
    seen.current = revision
  }, [revision])

  return state
}
