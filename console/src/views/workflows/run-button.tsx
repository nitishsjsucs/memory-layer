import { useState, type ReactNode } from "react"
import { Loader2, Play, Square } from "lucide-react"
import { api, type PolicyGrant, type WorkflowAgentsStatus } from "@/lib/api"
import { hasAck, setAck } from "@/lib/ack"
import { runAction, useConnection, usePolicy } from "@/lib/app-data"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { ConfirmDialog } from "@/components/confirm"

/** The workflow agents' standing grant in the policy (all four share one), if the policy has it. */
export function useWorkflowAgentGrant(): PolicyGrant | null {
  const policy = usePolicy()
  const grants = policy?.grants.workflow_discover ?? []
  return grants.find((g) => g.purpose === "workflow_mapping") ?? grants[0] ?? null
}

/** "up to 30 days back, 40 moments and 24,000 characters a read", from the grant. */
export function budgetText(g: PolicyGrant): string {
  const days = g.lookback_hours / 24
  const back = Number.isInteger(days) ? `${days} day${days === 1 ? "" : "s"}` : `${g.lookback_hours} hours`
  return `up to ${back} back, ${g.max_items} moments and ${g.max_chars.toLocaleString()} characters a read`
}

/** What starting the workflow agents sends where. Shown before they first start on this Mac. */
function SendExplainer() {
  const grant = useWorkflowAgentGrant()
  return (
    <>
      <p>
        The four workflow agents are Claude Code, run on this Mac with <b className="text-foreground">your own Claude Code login</b> and
        connected only to memoryd.
      </p>
      <p>
        They read the same apps and sites as your <b className="text-foreground">workflow mapping</b> consent, masked the same way, with
        larger budgets because they read whole work sessions{grant ? ` (${budgetText(grant)})` : ""}.
      </p>
      <p>
        What that access releases, masked text from your memory, is <b className="text-foreground">sent to Claude</b> through your login
        so the agents can reason about it. Every read writes a receipt, and you can stop them at any time.
      </p>
      <p className="text-xs">You're asked once on this Mac.</p>
    </>
  )
}

/**
 * Runs `start` right away if the owner has already acknowledged what the workflow agents send where; otherwise asks
 * first and remembers the answer on this Mac (lib/ack.ts). Render `dialog` somewhere in the caller.
 */
export function useSendAck(): { guard: (start: () => void, confirmLabel?: string) => void; dialog: ReactNode } {
  const [pending, setPending] = useState<{ start: () => void; label: string } | null>(null)
  const guard = (start: () => void, confirmLabel = "Start") => {
    if (hasAck("workflow-agents-send")) start()
    else setPending({ start, label: confirmLabel })
  }
  const dialog = (
    <ConfirmDialog
      open={pending !== null}
      onOpenChange={(o) => !o && setPending(null)}
      title="Start Memory Layer's workflow agents?"
      confirmLabel={pending?.label ?? "Start"}
      onConfirm={() => {
        setAck("workflow-agents-send")
        const p = pending
        setPending(null)
        p?.start()
      }}
    >
      <SendExplainer />
    </ConfirmDialog>
  )
  return { guard, dialog }
}

/** Whether the workflow agents run now, and whether starting them resumes an update that stopped short. */
export function runState(status: WorkflowAgentsStatus): { running: boolean; resumable: boolean } {
  return { running: status.running, resumable: status.run?.state === "incomplete" || status.cycle?.status === "paused" }
}

/** Start, resume or stop the workflow agents. The first start on this Mac asks first. */
export function RunButton({
  status,
  size = "sm",
  startLabel,
}: {
  status: { running: boolean; resumable: boolean }
  size?: "sm" | "xs"
  startLabel?: string
}) {
  const { online } = useConnection()
  const [busy, setBusy] = useState(false)
  const { guard, dialog } = useSendAck()
  const go = async (fn: () => Promise<unknown>) => {
    setBusy(true)
    await runAction(fn)
    setBusy(false)
    invalidate("routine")
  }
  if (status.running) {
    return (
      <Button size={size} variant="outline" disabled={busy || !online} onClick={() => go(api.stopWorkflowAgents)}>
        <Square aria-hidden /> Stop
      </Button>
    )
  }
  const resume = status.resumable
  return (
    <>
      <Button data-tour="workflow-run" size={size} disabled={busy || !online} onClick={() => guard(() => void go(api.runWorkflowAgents))}>
        {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}{" "}
        {resume ? "Resume update" : (startLabel ?? "Update now")}
      </Button>
      {dialog}
    </>
  )
}
