// Small pieces the Projects screen's panels share.
import { STATUS_STATES, type NoteType, type StatusState } from "@/lib/api"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"

export const STATE_LABEL: Record<StatusState, string> = { in_progress: "In progress", done: "Done", next: "Next", blocked: "Blocked" }
export const TYPE_LABEL: Record<NoteType, string> = { decision: "Decision", status: "Status", handoff: "Handoff" }

export function StateSelect({ value, onChange, label = "Status state" }: { value: StatusState; onChange: (s: StatusState) => void; label?: string }) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as StatusState)}>
      <SelectTrigger size="sm" className="w-36 text-[12.5px] text-foreground" aria-label={label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {STATUS_STATES.map((s) => (
          <SelectItem key={s} value={s} className="text-[12.5px]">
            {STATE_LABEL[s]}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
