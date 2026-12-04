import { useState } from "react"
import { Check, ChevronDown, Eye, EyeOff, X } from "lucide-react"
import type { Agent, LensResult, Policy } from "@/lib/api"
import { purposeLabel, reasonLabel } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import { AgentAvatar, Pill, type Tone } from "@/components/bits"

export interface LensChoice {
  agent: string
  purpose: string
}

type Access = { label: string; tone: Tone }

export function accessFor(agent: Agent, purpose: string, policy: Policy | null): Access {
  if (agent.grants.includes(purpose)) return { label: "Standing grant", tone: "ok" }
  if (agent.temporary.some((t) => t.purpose === purpose)) return { label: "Temporary", tone: "ok" }
  const p = policy?.purposes.find((x) => x.id === purpose)
  if (p?.requestable) return { label: "Would ask", tone: "warn" }
  return { label: "No access", tone: "muted" }
}

/** "See as" picker: agent × purpose. `agents` are outside agents only; the caller leaves out Memory Layer's own. */
export function SeeAsPicker({
  agents,
  policy,
  value,
  onChange,
}: {
  agents: Agent[]
  policy: Policy | null
  value: LensChoice | null
  onChange: (v: LensChoice | null) => void
}) {
  const [open, setOpen] = useState(false)
  const active = agents.filter((a) => a.status === "active")
  const purposes = policy?.purposes ?? []
  const current = value ? agents.find((a) => a.id === value.agent) : null

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant={value ? "default" : "outline"} size="sm" className="max-w-[300px]" aria-label={`See as: ${value ? `${current?.name ?? value.agent}, ${purposeLabel(value.purpose)}` : "you"}`}>
          {value ? <Eye /> : <EyeOff className="opacity-60" />}
          <span className="text-xs opacity-70">See as</span>
          <span className="truncate">{value ? `${current?.name ?? value.agent} · ${purposeLabel(value.purpose)}` : "You"}</span>
          <ChevronDown className="opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-[340px] p-0">
        <div className="border-b px-3 py-2">
          <p className="text-[13px] font-semibold" id="see-as-title">
            See your memory as an agent
          </p>
          <p className="text-xs text-muted-foreground">A dry run: nothing is released and no receipt is written.</p>
        </div>
        <div className="max-h-[360px] overflow-y-auto p-1" role="group" aria-labelledby="see-as-title">
          <button
            type="button"
            aria-pressed={!value}
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[13px] hover:bg-accent"
            onClick={() => {
              onChange(null)
              setOpen(false)
            }}
          >
            <span className="grid size-7 place-items-center rounded-md border bg-muted" aria-hidden>
              <EyeOff className="size-3.5" />
            </span>
            <span className="flex-1">You (everything)</span>
            {!value && <Check className="size-4" aria-hidden />}
          </button>
          {active.length === 0 && <p className="px-2 py-3 text-xs text-muted-foreground">No agents are connected yet.</p>}
          {active.map((a) => (
            <div key={a.id} className="mt-1 border-t pt-1" role="group" aria-label={a.name}>
              <div className="flex items-center gap-2 px-2 py-1">
                <AgentAvatar name={a.name} className="size-6 text-xs" />
                <span className="text-xs font-semibold">{a.name}</span>
              </div>
              {purposes.map((p) => {
                const acc = accessFor(a, p.id, policy)
                const on = value?.agent === a.id && value.purpose === p.id
                return (
                  <button
                    key={p.id}
                    type="button"
                    aria-pressed={on}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-md py-1.5 pr-2 pl-10 text-left text-[13px] hover:bg-accent",
                      on && "bg-accent",
                    )}
                    onClick={() => {
                      onChange({ agent: a.id, purpose: p.id })
                      setOpen(false)
                    }}
                  >
                    <span className="min-w-0 flex-1 truncate">{purposeLabel(p.id)}</span>
                    <Pill tone={acc.tone}>{acc.label}</Pill>
                    {on && <Check className="size-4" aria-hidden />}
                  </button>
                )
              })}
            </div>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}

/** The strip that says what the lens is doing, as in the console design. */
export function LensBar({
  agentName,
  purpose,
  result,
  dayLabel,
  onClose,
}: {
  agentName: string
  purpose: string
  result: LensResult | null
  dayLabel: string
  onClose: () => void
}) {
  const visible = result && result.decision !== "deny"
  return (
    <div className="flex min-h-10 items-center gap-3 rounded-lg bg-primary px-3 py-1.5 text-primary-foreground shadow-sm">
      <Eye className="size-4 shrink-0 opacity-80" aria-hidden />
      <p className="min-w-0 flex-1 truncate text-[13px]" aria-live="polite">
        <b className="font-semibold">
          {agentName} · {purposeLabel(purpose)}
        </b>{" "}
        {!result ? (
          <span className="opacity-70">checking…</span>
        ) : visible ? (
          <>
            {result.decision === "would_ask" ? "could see" : "can see"}{" "}
            <b className="tabular">{result.counts.visible}</b> of <span className="tabular">{result.counts.visible + result.counts.hidden}</span> moments ·{" "}
            <span className="opacity-70">{dayLabel}</span>
          </>
        ) : (
          <span className="opacity-80">can't see anything · {result.message}</span>
        )}
      </p>
      {visible && result.decision === "would_ask" && (
        <span className="inline-flex h-5 items-center rounded-full border border-primary-foreground/35 px-2 text-xs whitespace-nowrap">
          if you approve
        </span>
      )}
      {visible && (
        <div className="hidden items-center gap-1 @3xl/main:flex">
          {Object.entries(result.counts.hidden_by_reason)
            .sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0))
            .slice(0, 3)
            .map(([r, n]) => (
              <span
                key={r}
                className="inline-flex h-5 items-center gap-1 rounded-full border border-primary-foreground/25 px-2 text-xs whitespace-nowrap opacity-90"
              >
                {reasonLabel(r)} <b className="tabular">{n}</b>
              </span>
            ))}
        </div>
      )}
      <Button
        size="icon-xs"
        variant="ghost"
        className="text-primary-foreground hover:bg-primary-foreground/15 hover:text-primary-foreground"
        onClick={onClose}
        aria-label="Turn off the lens"
      >
        <X />
      </Button>
    </div>
  )
}
