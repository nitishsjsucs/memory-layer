// Pieces the Automations screen's cards share: schedule, tools and model pickers, labels, the finder's first-use note.
import { useState, type ReactNode } from "react"
import type { AutomationsStatus, RunCost } from "@/lib/api"
import { hasAck, setAck } from "@/lib/ack"
import { cn } from "@/lib/utils"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { ConfirmDialog } from "@/components/confirm"
import type { Tone } from "@/components/bits"

export const HEALTH: Record<string, { label: string; tone: Tone; help: string }> = {
  new: { label: "No result yet", tone: "muted", help: "It has not run yet. A test run shows what it hands back." },
  ok: { label: "Working", tone: "ok", help: "Its recent runs handed back a result." },
  empty: { label: "Empty results", tone: "warn", help: "Its recent runs handed back nothing useful. The finder may propose a repair." },
  failing: { label: "Failing", tone: "bad", help: "Its recent runs failed. The finder may propose a repair." },
}

export const RESULT_STATE: Record<string, { label: string; tone: Tone }> = {
  finished: { label: "Finished", tone: "ok" },
  failed: { label: "Failed", tone: "bad" },
  stopped: { label: "Stopped", tone: "muted" },
  timed_out: { label: "Timed out", tone: "bad" },
}

const SCHEDULES = ["manual", "daily", "weekly", "every 12h", "every 2d"]

/** "Only when you run it", "Every day", "Every 12 hours". */
export function scheduleLabel(s: string): string {
  if (s === "manual") return "Only when you run it"
  if (s === "daily") return "Every day"
  if (s === "weekly") return "Every week"
  const m = /^every\s+(\d+)\s*([mhd])$/.exec(s.trim())
  if (m) {
    const n = Number(m[1])
    const unit = { m: "minute", h: "hour", d: "day" }[m[2] as "m" | "h" | "d"]
    return `Every ${n === 1 ? "" : `${n} `}${unit}${n === 1 ? "" : "s"}`
  }
  return s
}

export function usd(n: number | null | undefined): string {
  if (n == null) return "—"
  return n < 0.01 && n > 0 ? "under $0.01" : `$${n.toFixed(2)}`
}

export function costText(c: RunCost | null | undefined): string | null {
  return c?.usd != null ? usd(c.usd) : null
}

export function SchedulePicker({
  value,
  onChange,
  disabled,
  label,
  className,
}: {
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  label: string
  className?: string
}) {
  const options = SCHEDULES.includes(value) ? SCHEDULES : [value, ...SCHEDULES]
  return (
    <Select value={value} onValueChange={onChange} disabled={disabled}>
      <SelectTrigger size="sm" className={cn("w-[190px]", className)} aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map((s) => (
          <SelectItem key={s} value={s}>
            {scheduleLabel(s)}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

/** The tools it was proposed (or approved) with: the owner can only take some away, never add one. */
export function ToolsPicker({
  within,
  value,
  onChange,
  allowed,
  disabled,
  idPrefix,
}: {
  within: string[]
  value: string[]
  onChange: (v: string[]) => void
  allowed: AutomationsStatus["allowed_tools"]
  disabled?: boolean
  idPrefix: string
}) {
  const summary = (t: string) => allowed.find((a) => a.name === t)?.summary
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-muted-foreground">Tools (you can only take some away)</legend>
      {within.map((t) => {
        const on = value.includes(t)
        const last = on && value.length === 1
        const id = `${idPrefix}-tool-${t}`
        return (
          <div key={t} className="flex items-start gap-2 text-[12.5px]">
            <input
              id={id}
              type="checkbox"
              className="mt-0.5 size-3.5 accent-primary"
              checked={on}
              disabled={disabled || last}
              onChange={(e) => onChange(e.target.checked ? within.filter((x) => x === t || value.includes(x)) : value.filter((x) => x !== t))}
            />
            <label htmlFor={id} className="min-w-0">
              <code className="font-mono text-xs">{t}</code>
              {summary(t) && <span className="block text-xs text-muted-foreground">{summary(t)}</span>}
              {last && <span className="block text-xs text-muted-foreground">It needs at least one tool.</span>}
            </label>
          </div>
        )
      })}
    </fieldset>
  )
}

export function ModelPicker({
  value,
  onChange,
  models,
  disabled,
  labelledBy,
}: {
  value: string
  onChange: (v: string) => void
  models: Record<string, string>
  disabled?: boolean
  labelledBy: string
}) {
  return (
    <ToggleGroup
      type="single"
      size="sm"
      variant="outline"
      value={value}
      disabled={disabled}
      onValueChange={(v) => v && v !== value && onChange(v)}
      aria-labelledby={labelledBy}
      className="mt-1"
    >
      {Object.entries(models).map(([id, label]) => (
        <ToggleGroupItem key={id} value={id} className="h-7 px-2.5 text-xs">
          {label.replace("Claude ", "")}
        </ToggleGroupItem>
      ))}
    </ToggleGroup>
  )
}

/** A list of scope lines ("Apps: …", "Up to 7 days back"), as memoryd words them. */
export function ScopeList({ lines, className }: { lines: string[]; className?: string }) {
  return (
    <ul className={cn("space-y-0.5 text-xs text-muted-foreground", className)}>
      {lines.map((l) => (
        <li key={l} className="flex gap-1.5">
          <span aria-hidden>·</span>
          <span className="min-w-0">{l}</span>
        </li>
      ))}
    </ul>
  )
}

/** What starting the automation finder sends where. Shown before it first starts on this Mac. */
function FinderExplainer({ scope }: { scope: string[] | null }) {
  return (
    <>
      <p>
        The automation finder is Claude Code, run on this Mac with <b className="text-foreground">your own Claude Code login</b> and
        connected only to memoryd.
      </p>
      <p>
        It reads the workflows you reviewed and your recent screen and typing, inside this scope, masked the same way as for any agent:
      </p>
      {scope && <ScopeList lines={scope} />}
      <p>
        What it reads is <b className="text-foreground">sent to Claude</b> through your login. It writes nothing but one proposal: nothing
        is created until you approve it here. Every read writes a receipt.
      </p>
      <p className="text-xs">You're asked once on this Mac.</p>
    </>
  )
}

/**
 * Runs `start` right away if the owner already read what the finder sends where; otherwise asks first and remembers the
 * answer on this Mac (lib/ack.ts). Render `dialog` somewhere in the caller.
 */
export function useFinderAck(scope: string[] | null): { guard: (start: () => void) => void; dialog: ReactNode } {
  const [pending, setPending] = useState<(() => void) | null>(null)
  const guard = (start: () => void) => {
    if (hasAck("automate-send")) start()
    else setPending(() => start)
  }
  const dialog = (
    <ConfirmDialog
      open={pending !== null}
      onOpenChange={(o) => !o && setPending(null)}
      title="Start the automation finder?"
      confirmLabel="Start"
      onConfirm={() => {
        setAck("automate-send")
        const p = pending
        setPending(null)
        p?.()
      }}
    >
      <FinderExplainer scope={scope} />
    </ConfirmDialog>
  )
  return { guard, dialog }
}
