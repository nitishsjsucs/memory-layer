// Choosing a time to forget: drag on the timeline, or type exact times here. Nothing is deleted from this bar; it opens
// the Forget dialog, which shows what the range holds first.
import { useId } from "react"
import { Eraser, X } from "lucide-react"
import { fmtWhenDay } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

const pad = (n: number) => String(n).padStart(2, "0")

/** A time as a datetime-local value, in local time to the second. */
function toInput(t: number): string {
  const d = new Date(t)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/** A datetime-local value (local time) as ms, or null when it is incomplete. */
function fromInput(v: string): number | null {
  if (!v) return null
  const t = new Date(v).getTime()
  return Number.isNaN(t) ? null : t
}

export function RangeBar({
  day,
  range,
  onRange,
  onForget,
  onCancel,
}: {
  day: Date
  range: [number, number] | null
  onRange: (r: [number, number] | null) => void
  onForget: (from: string, to: string) => void
  onCancel: () => void
}) {
  const id = useId()
  const [a, b] = range ?? [null, null]
  const valid = a !== null && b !== null && a < b
  const set = (which: 0 | 1, v: string) => {
    const t = fromInput(v)
    if (t === null) return
    const base: [number, number] = range ?? [day.getTime(), day.getTime()]
    const next: [number, number] = which === 0 ? [t, base[1]] : [base[0], t]
    onRange(next)
  }
  return (
    <div
      role="group"
      aria-label="Choose a time to forget"
      data-tour="forget-range"
      className="mb-2 flex flex-wrap items-end gap-x-3 gap-y-2 rounded-lg border border-bad-bd bg-bad-bg/40 px-3 py-2"
    >
      <p className="basis-full text-xs">
        Drag across the timeline to mark a stretch of time, or type exact times. Nothing is deleted until you confirm in the
        next step, which first shows what the time holds.
      </p>
      {/* 16rem: a 12-hour locale's date, time to the second and AM/PM, plus the picker icon, without clipping */}
      <div className="grid min-w-0 gap-1">
        <Label htmlFor={`${id}-from`} className="text-xs">
          From
        </Label>
        <Input
          id={`${id}-from`}
          type="datetime-local"
          step={1}
          className="h-8 w-64 max-w-full text-[13px] tabular"
          value={a !== null ? toInput(a) : ""}
          onChange={(e) => set(0, e.target.value)}
        />
      </div>
      <div className="grid min-w-0 gap-1">
        <Label htmlFor={`${id}-to`} className="text-xs">
          To
        </Label>
        <Input
          id={`${id}-to`}
          type="datetime-local"
          step={1}
          className="h-8 w-64 max-w-full text-[13px] tabular"
          value={b !== null ? toInput(b) : ""}
          onChange={(e) => set(1, e.target.value)}
        />
      </div>
      <Button
        size="sm"
        variant="destructive"
        disabled={!valid}
        onClick={() => valid && onForget(new Date(a!).toISOString(), new Date(b!).toISOString())}
      >
        <Eraser /> Forget this time…
      </Button>
      <Button size="sm" variant="ghost" onClick={onCancel}>
        <X /> Cancel
      </Button>
      <p className="min-w-[180px] flex-1 text-xs text-muted-foreground" aria-live="polite">
        {range && !valid ? "The start must be before the end." : valid ? `${fmtWhenDay(new Date(a!).toISOString())} to ${fmtWhenDay(new Date(b!).toISOString())}` : ""}
      </p>
    </div>
  )
}
