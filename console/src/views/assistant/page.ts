// The page the owner has open, as the assistant is told about it: identifiers only (which screen, and the workflow,
// moment, day, agent or receipt it shows). memoryd builds what the model reads from these, with the assistant's own
// access, masked (memoryd/assistant/page.py); the console never sends what it has rendered.
import { useMemo } from "react"
import { api, type AssistantPage } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { useAsync, useRoute } from "@/lib/hooks"
import { screenFor } from "@/screens"

export interface OpenPage {
  page: AssistantPage
  /** What is attached, in words, shown above the composer. */
  label: string
  /** The workflow on screen, when there is one: what "Give feedback on this workflow" is about. */
  workflowId: string | null
}

function dayLabel(day: string): string {
  const d = new Date(`${day}T12:00:00`)
  return Number.isNaN(d.getTime()) ? day : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })
}

export function useOpenPage(): OpenPage {
  const route = useRoute()
  const { online } = useConnection()
  const screen = screenFor(route.path)
  const get = (k: string) => route.query.get(k) || undefined
  const tab = get("tab")
  const wf = get("wf")
  // The Workflows tab shows its first workflow when none is named, as memoryd assumes too.
  const catalog = screen.id === "workflows" && (!tab || tab === "catalog") && !get("archived")
  const first = useAsync(() => api.workflows().then((d) => d.workflows[0]?.id ?? null), [], {
    enabled: online && catalog && !wf,
    refreshOn: ["catalog"],
  })
  const firstId = catalog && !wf ? (first.data ?? null) : null
  const key = route.query.toString()

  return useMemo(() => {
    const page: AssistantPage = { screen: screen.id }
    const q = new URLSearchParams(key)
    const v = (k: string) => q.get(k) || undefined
    let label = screen.label
    let workflowId: string | null = null
    if (screen.id === "workflows") {
      const t = v("tab")
      if (t && t !== "catalog") page.tab = t
      if (t === "day" && v("day")) page.day = v("day")
      const id = v("wf") ?? firstId
      if ((!t || t === "catalog") && id) {
        page.workflow_id = workflowId = id
        label = "the workflow you have open"
      } else if (t === "agents") label = "Workflows · workflow agents"
      else if (t === "day") label = `Workflows · ${page.day ? dayLabel(page.day) : "a day"}`
    } else if (screen.id === "memory") {
      page.ref = v("m")
      page.day = v("day")
      page.q = v("q")
      label = page.ref ? "the moment you have open" : `Memory · ${page.day ? dayLabel(page.day) : "today"}`
      if (page.q) label += " and your search"
    } else if (screen.id === "agents") {
      page.agent_id = v("agent")
      if (page.agent_id) label = "this agent's access"
    } else if (screen.id === "receipts") {
      const seq = Number(v("seq"))
      if (Number.isInteger(seq) && seq > 0) {
        page.receipt_seq = seq
        label = `receipt ${seq}`
      }
    }
    for (const k of Object.keys(page) as (keyof AssistantPage)[]) if (page[k] === undefined) delete page[k]
    return { page, label, workflowId }
  }, [screen.id, screen.label, key, firstId])
}
