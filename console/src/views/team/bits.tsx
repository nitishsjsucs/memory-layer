// Small pieces the Team screen's panels share.
import type { ReactNode } from "react"
import { BookOpen, FileText, Sparkles, StickyNote, type LucideIcon } from "lucide-react"
import type { LibraryItem } from "@/lib/api"
import { cn } from "@/lib/utils"

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export const VERIFIED_NOTE = "Verified against the author's memory by text match, not execution-tested."

export const KIND: Record<LibraryItem["kind"], { label: string; icon: LucideIcon }> = {
  workflow: { label: "Workflow", icon: BookOpen },
  skill: { label: "Skill draft", icon: Sparkles },
  note: { label: "Note", icon: StickyNote },
}

export const kindOf = (k: string) => KIND[k as LibraryItem["kind"]] ?? { label: k, icon: FileText }

/** A member's fingerprint, in its groups of four, for reading aloud and comparing. */
export function Fingerprint({ value, className }: { value: string; className?: string }) {
  return (
    <code className={cn("font-mono text-xs tracking-wide break-all text-foreground", className)} aria-label={`Fingerprint ${value}`}>
      {value}
    </code>
  )
}

/** A card with a heading, the layout every Team panel uses. */
export function Panel({
  id,
  title,
  description,
  actions,
  children,
  className,
}: {
  id: string
  title: string
  description?: ReactNode
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section data-tour={id} aria-labelledby={id} className={cn("rounded-xl border bg-card p-4 shadow-xs", className)}>
      <div className="flex flex-wrap items-start gap-2">
        <div className="min-w-0 flex-1">
          <h2 id={id} className="text-[14px] font-semibold">
            {title}
          </h2>
          {description && <div className="mt-0.5 text-xs text-muted-foreground">{description}</div>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  )
}
