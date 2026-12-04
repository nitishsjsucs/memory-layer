/**
 * How the guided demo shows what a step did: each agent's call as that agent received it (decision, what it got,
 * the receipt), and the step's facts. Everything shown here came back from memoryd in this step; nothing is typed in.
 */
import type { ReactNode } from "react"
import type { DemoAgentResult, ReleasedSession, ReleasedWorkflow } from "@/lib/api"
import { useAgentName } from "@/lib/app-data"
import { fmtTime, purposeLabel, reasonLabel } from "@/lib/format"
import { cn } from "@/lib/utils"
import { AgentAvatar } from "@/components/bits"
import type { Fact } from "./ensure"
import { Masked } from "./masked"

export type StepResult = {
  calls?: DemoAgentResult[]
  facts?: Fact[]
  /** Anything else to show under the step. */
  node?: ReactNode
} | null

/** One part of a get_context answer (memoryd/tools/context.py). */
export interface ContextPart {
  part: "workflows" | "recent" | "memory" | string
  items: Record<string, unknown>[]
  note?: string | null
  truncated?: boolean
}

const PART_LABEL: Record<string, [string, string]> = {
  workflows: ["reviewed workflow", "reviewed workflows"],
  recent: ["recent moment", "recent moments"],
  memory: ["relevant moment", "relevant moments"],
}

const UNIT: Record<string, [string, string]> = {
  find_workflows: ["workflow", "workflows"],
  get_workflow: ["workflow", "workflows"],
  reconstruct_day: ["work session", "work sessions"],
  team_context: ["team item", "team items"],
}

export const plural = (n: number, [one, many]: [string, string]) => `${n} ${n === 1 ? one : many}`

function parts(r: DemoAgentResult): ContextPart[] {
  return Array.isArray(r.result.parts) ? (r.result.parts as ContextPart[]) : []
}

function DecisionLine({ r }: { r: DemoAgentResult }) {
  const d = r.result.decision
  const n = r.result.items?.length ?? 0
  const tone = d === "allow" ? "ok" : d === "consent_pending" ? "warn" : "bad"
  const got =
    r.tool === "get_context"
      ? parts(r)
          .map((p) => plural(p.items.length, PART_LABEL[p.part] ?? ["item", "items"]))
          .join(", ")
      : n
        ? plural(n, UNIT[r.tool] ?? ["snippet", "snippets"])
        : ""
  const text =
    d === "allow"
      ? r.tool === "request_access" || r.tool === "my_access"
        ? "Allowed"
        : got
          ? `Allowed · ${got}`
          : "Allowed · nothing in its access matched"
      : d === "consent_pending"
        ? "Waiting for your consent · nothing read"
        : `Refused · ${reasonLabel(r.result.reason)}`
  const cls = { ok: "border-ok-bd bg-ok-bg text-ok-fg", warn: "border-warn-bd bg-warn-bg text-warn-fg", bad: "border-bad-bd bg-bad-bg text-bad-fg" }[tone]
  return <span className={cn("inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium", cls)}>{text}</span>
}

/** What the agent asked, in its own words where it gave any. */
function asked(r: DemoAgentResult): string {
  const a = r.args
  if (typeof a.task === "string") return a.task
  if (typeof a.query === "string") return a.query
  if (typeof a.reason === "string") return a.reason
  if (r.tool === "recent_activity") return "What was the user just doing?"
  if (r.tool === "find_workflows") return "What work does the user repeat?"
  if (r.tool === "reconstruct_day") return `What did the user work on ${typeof a.day === "string" ? a.day : "today"}?`
  if (r.tool === "team_context") return `What did the team decide${typeof a.project === "string" ? ` about “${a.project}”` : ""}?`
  return ""
}

export function AgentCall({ r }: { r: DemoAgentResult }) {
  const agentName = useAgentName()
  const name = r.agent === "stranger" ? "An agent that was never connected" : agentName(r.agent)
  const ask = asked(r)
  const rec = r.receipt
  const withheld = rec?.withheld?.count ?? 0
  const masked = rec ? Object.entries(rec.masked ?? {}) : []
  const allowed = r.result.decision === "allow"
  return (
    <div className="space-y-2 rounded-lg border bg-background p-3">
      <div className="flex items-center gap-2">
        <AgentAvatar name={name} className="size-6 text-xs" />
        <div className="min-w-0 text-[12.5px] leading-tight">
          <b className="font-semibold">{name}</b>
          <span className="text-muted-foreground">
            {" "}
            · <code className="text-xs">{r.tool}</code> · {purposeLabel((r.args.purpose as string) ?? "")}
          </span>
        </div>
      </div>
      {ask && <p className="rounded-md bg-muted/60 px-2 py-1.5 text-[12.5px] italic">“{ask}”</p>}
      <DecisionLine r={r} />
      {r.result.message && !allowed && <p className="text-[12px] text-muted-foreground">{r.result.message}</p>}
      {allowed && r.tool === "get_context" ? (
        <ContextParts parts={parts(r)} />
      ) : allowed && (r.tool === "find_workflows" || r.tool === "get_workflow") ? (
        <WorkflowItems items={r.result.items as unknown as ReleasedWorkflow[]} />
      ) : allowed && r.tool === "reconstruct_day" ? (
        <SessionItems items={r.result.items as unknown as ReleasedSession[]} />
      ) : allowed && r.tool === "team_context" ? (
        <TeamItems items={(r.result.items ?? []) as unknown as Record<string, unknown>[]} />
      ) : (
        allowed && !!r.result.items?.length && <MomentItems items={r.result.items} />
      )}
      {r.result.note && <p className="text-xs text-muted-foreground italic">Note to the agent: {r.result.note}</p>}
      {rec && (
        <p className="border-t pt-1.5 text-xs text-muted-foreground">
          Receipt #{rec.seq}
          {rec.decision === "allow" && rec.tool !== "my_access" && rec.tool !== "request_access" && (
            <>
              {" "}
              · released {rec.released.length} · withheld {withheld}
              {withheld > 0 &&
                ` (${Object.entries(rec.withheld.by_reason)
                  .map(([k, v]) => `${reasonLabel(k).toLowerCase()} ${v}`)
                  .join(", ")})`}
              {masked.length > 0 && ` · masked ${masked.map(([k, v]) => `${k} ${v}`).join(", ")}`}
              {rec.grant && ` · ${rec.grant.startsWith("consent:") ? "under your consent" : "under its standing grant"}`}
            </>
          )}
        </p>
      )}
    </div>
  )
}

function MomentItems({ items }: { items: { time?: string; app?: string; speaker?: string; text: string }[] }) {
  return (
    <ul className="max-h-[210px] space-y-1.5 overflow-y-auto pr-1">
      {items.map((it, i) => (
        <li key={i} className="text-[12px] leading-snug">
          <span className="mr-1.5 font-mono text-xs text-muted-foreground">
            {it.time ? fmtTime(it.time) : ""} {it.app ?? it.speaker ?? ""}
          </span>
          <Masked text={it.text} />
        </li>
      ))}
    </ul>
  )
}

/** get_context's answer: one block per part, each with what memoryd said about it. */
function ContextParts({ parts }: { parts: ContextPart[] }) {
  return (
    <div className="max-h-[320px] space-y-2.5 overflow-y-auto pr-1">
      {parts.map((p) => (
        <div key={p.part} className="space-y-1">
          <p className="text-xs font-semibold">
            {plural(p.items.length, PART_LABEL[p.part] ?? ["item", "items"])}
            {p.truncated ? <span className="font-normal text-muted-foreground"> · more matched than fit</span> : null}
          </p>
          {p.part === "workflows" ? (
            <WorkflowItems items={p.items as unknown as ReleasedWorkflow[]} />
          ) : (
            <MomentItems items={(p.items as { time?: string; app?: string; text: string }[]).slice(0, 3)} />
          )}
          {p.part !== "workflows" && p.items.length > 3 && <p className="text-xs text-muted-foreground">and {p.items.length - 3} more</p>}
          {p.note && <p className="text-xs text-muted-foreground italic">{p.note}</p>}
        </div>
      ))}
    </div>
  )
}

/** find_workflows / get_workflow / get_context's workflows, as the agent received them: shaped by its own access. */
function WorkflowItems({ items }: { items: (ReleasedWorkflow & { shape?: string })[] }) {
  if (!items?.length) return null
  return (
    <div className="space-y-2.5">
      {items.map((w, i) => (
        <div key={i} className="text-[12px] leading-snug">
          {w.partial ? (
            <p className="rounded bg-warn-bg/60 px-1.5 py-0.5 text-xs text-warn-fg">
              {w.note} {w.steps_withheld ? `${plural(w.steps_withheld, ["step", "steps"])} withheld.` : ""}
            </p>
          ) : (
            <p className="font-semibold">
              {w.workflow}{" "}
              <span className="font-normal text-muted-foreground">
                {w.typical_minutes != null && `· about ${Math.round(w.typical_minutes)} min`}
                {w.quality && ` · ${w.quality} evidence`}
                {w.shape && ` · ${w.shape === "full" ? "in full" : "outline"}`}
              </span>
            </p>
          )}
          <ol className="mt-1 space-y-0.5">
            {w.steps.map((s) => (
              <li key={s.n} className="flex gap-1.5">
                <span className="w-4 shrink-0 text-right font-mono text-xs text-muted-foreground">{s.n}</span>
                <span className="min-w-0">
                  <b className="font-medium">{s.name}</b>
                  {s.apps?.length ? <span className="ml-1 font-mono text-xs text-muted-foreground">{s.apps.join(", ")}</span> : null}
                </span>
              </li>
            ))}
          </ol>
        </div>
      ))}
    </div>
  )
}

function SessionItems({ items }: { items: ReleasedSession[] }) {
  if (!items?.length) return null
  return (
    <ul className="max-h-[230px] space-y-1.5 overflow-y-auto pr-1">
      {items.map((s, i) => (
        <li key={i} className="text-[12px] leading-snug">
          <span className="mr-1.5 font-mono text-xs text-muted-foreground">
            {s.from ? fmtTime(s.from) : ""} {s.minutes ? `${s.minutes} min` : ""}
          </span>
          <b className="font-semibold">{s.workflow ?? "Not part of a reviewed workflow"}</b>
          {s.first?.text && (
            <span className="block text-muted-foreground">
              <Masked text={s.first.text} />
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

/** team_context's items: a teammate's shared item, with its author (memoryd/tools/team_context.py). */
function TeamItems({ items }: { items: Record<string, unknown>[] }) {
  if (!items.length) return null
  return (
    <ul className="space-y-1.5">
      {items.map((it, i) => (
        <li key={i} className="text-[12px] leading-snug">
          <span className="mr-1.5 text-xs text-muted-foreground">
            {String(it.kind ?? "item")} · {String(it.author ?? "")}
            {it.yours ? " (you)" : ""}
          </span>
          <Masked text={String(it.text ?? it.title ?? "")} />
        </li>
      ))}
    </ul>
  )
}

export function Facts({ facts }: { facts: Fact[] }) {
  if (!facts.length) return null
  return (
    <ul className="space-y-1 rounded-lg border bg-background p-3 text-[12.5px]">
      {facts.map((f, i) => (
        <li key={i} className="flex gap-2">
          <span
            aria-hidden
            className={cn("mt-1.5 size-1.5 shrink-0 rounded-full", f.tone === "bad" ? "bg-bad-dot" : f.tone === "warn" ? "bg-warn-dot" : "bg-ok-dot")}
          />
          <span>{f.text}</span>
        </li>
      ))}
    </ul>
  )
}

export function Result({ res }: { res: StepResult }) {
  if (!res) return null
  return (
    <div className="space-y-2">
      {res.facts && <Facts facts={res.facts} />}
      {res.calls?.map((c, i) => <AgentCall key={i} r={c} />)}
      {res.node}
    </div>
  )
}
