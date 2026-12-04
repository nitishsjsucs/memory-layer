// The mark beside prose the workflow agents have not rewritten since memoryd asked them to (markers.staleProse).
import { cn } from "@/lib/utils"
import { STALE_TAG } from "./markers"

export function StaleTag({ why, className }: { why: string; className?: string }) {
  return (
    <span
      title={why}
      className={cn(
        "ml-1.5 inline-flex h-5 items-center rounded-full border border-dashed border-warn-bd px-1.5 align-middle text-xs font-normal whitespace-nowrap text-warn-fg",
        className,
      )}
    >
      {STALE_TAG}
      <span className="sr-only">: {why}</span>
    </span>
  )
}
