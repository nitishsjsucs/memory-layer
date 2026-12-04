import { useState, type ReactNode } from "react"
import { Check, Copy, Keyboard, Mic, Monitor, type LucideIcon } from "lucide-react"
import { toast } from "sonner"
import { cn } from "@/lib/utils"
import type { ConsentStatus, Decision, Source } from "@/lib/api"
import { CONSENT_STATUS_LABEL, DECISION_LABEL, initials, reasonLabel } from "@/lib/format"
import { Button } from "@/components/ui/button"

/* ---------------------------------------------------------------- badges */

const TONE = {
  ok: "bg-ok-bg border-ok-bd text-ok-fg",
  warn: "bg-warn-bg border-warn-bd text-warn-fg",
  bad: "bg-bad-bg border-bad-bd text-bad-fg",
  muted: "bg-muted border-border text-muted-foreground",
  outline: "bg-transparent border-border text-foreground",
} as const

const DOT = {
  ok: "bg-ok-dot",
  warn: "bg-warn-dot",
  bad: "bg-bad-dot",
  muted: "bg-muted-foreground/60",
  outline: "bg-foreground/60",
} as const

export type Tone = keyof typeof TONE

export function Pill({
  tone = "muted",
  dot = false,
  className,
  children,
  title,
}: {
  tone?: Tone
  dot?: boolean
  className?: string
  children: ReactNode
  title?: string
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex h-5 shrink-0 items-center gap-1.5 rounded-full border px-2 text-xs leading-none font-medium whitespace-nowrap",
        TONE[tone],
        className,
      )}
    >
      {dot && <span className={cn("size-1.5 rounded-full", DOT[tone])} />}
      {children}
    </span>
  )
}

export const DECISION_TONE: Record<Decision, Tone> = { allow: "ok", deny: "bad", pending: "warn", error: "bad" }

export function DecisionBadge({ decision, className }: { decision: Decision; className?: string }) {
  return (
    <Pill tone={DECISION_TONE[decision] ?? "muted"} dot className={className}>
      {DECISION_LABEL[decision] ?? decision}
    </Pill>
  )
}

const CONSENT_TONE: Record<ConsentStatus, Tone> = {
  pending: "warn",
  approved: "ok",
  denied: "bad",
  expired: "muted",
  revoked: "muted",
  used: "muted",
}

export function ConsentStatusBadge({ status }: { status: ConsentStatus }) {
  return (
    <Pill tone={CONSENT_TONE[status] ?? "muted"} dot>
      {CONSENT_STATUS_LABEL[status] ?? status}
    </Pill>
  )
}

/** Hidden-moment reason, drawn with the same hatch as the timeline. */
export function ReasonChip({ reason, count, className }: { reason: string; count?: number; className?: string }) {
  return (
    <span
      className={cn(
        "hatch inline-flex h-5 shrink-0 items-center gap-1 rounded-full border border-dashed border-muted-foreground/50 bg-muted/60 px-2 text-xs leading-none whitespace-nowrap text-muted-foreground",
        className,
      )}
    >
      {reasonLabel(reason)}
      {count !== undefined && <b className="font-semibold text-foreground tabular">{count}</b>}
    </span>
  )
}

/* ------------------------------------------------------------- identities */

export function AgentAvatar({ name, className, revoked }: { name: string; className?: string; revoked?: boolean }) {
  return (
    <span
      className={cn(
        "grid size-7 shrink-0 place-items-center rounded-md border bg-muted text-xs font-semibold tracking-tight text-foreground",
        revoked && "text-muted-foreground line-through",
        className,
      )}
      aria-hidden
    >
      {initials(name)}
    </span>
  )
}

export const SOURCE_ICON: Record<Source, LucideIcon> = { screen: Monitor, audio: Mic, input: Keyboard }

export function SourceDot({ source, className }: { source: Source; className?: string }) {
  return (
    <span
      className={cn("inline-block size-2 shrink-0 rounded-full", className)}
      style={{ background: `var(--src-${source})` }}
      aria-hidden
    />
  )
}

export function SourceIcon({ source, className }: { source: Source; className?: string }) {
  const I = SOURCE_ICON[source] ?? Monitor
  return <I className={cn("size-3.5 shrink-0", className)} style={{ color: `var(--src-${source})` }} aria-hidden />
}

export function StatusDot({ tone, pulse, className }: { tone: Tone; pulse?: boolean; className?: string }) {
  return (
    <span className={cn("relative inline-flex size-2 shrink-0", className)} aria-hidden>
      {pulse && <span className={cn("ml-ping absolute inset-0 rounded-full opacity-60", DOT[tone])} />}
      <span className={cn("relative inline-flex size-2 rounded-full", DOT[tone])} />
    </span>
  )
}

/* ---------------------------------------------------------------- layout */

export function EmptyState({
  icon: Icon,
  title,
  children,
  action,
  className,
}: {
  icon?: LucideIcon
  title: string
  children?: ReactNode
  /** A button that resolves the empty state (e.g. start something). */
  action?: ReactNode
  className?: string
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center gap-1.5 px-6 py-10 text-center", className)}>
      {Icon && (
        <span className="mb-1 grid size-9 place-items-center rounded-full border bg-muted/60">
          <Icon className="size-4 text-muted-foreground" aria-hidden />
        </span>
      )}
      <p className="text-[13px] font-medium">{title}</p>
      {children && <div className="max-w-sm text-xs text-muted-foreground">{children}</div>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  )
}

export function SectionLabel({ children, className, right }: { children: ReactNode; className?: string; right?: ReactNode }) {
  return (
    <div className={cn("flex items-center gap-2 text-xs font-medium tracking-wide text-muted-foreground uppercase", className)}>
      <span>{children}</span>
      {right && <span className="ml-auto normal-case tracking-normal">{right}</span>}
    </div>
  )
}

/**
 * A screen's title, description and buttons. The text keeps at least 30rem (or the whole width when there is less):
 * when the buttons do not fit beside that, they move below it instead of squeezing it into a narrow column. This
 * follows the header's own width, so a docked assistant panel has the same effect as a narrow window.
 */
export function PageHeader({ title, description, actions }: { title: string; description?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end gap-x-4 gap-y-2">
      <div className="min-w-0 flex-[1_1_30rem]">
        <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
        {description && <p className="max-w-[80ch] text-[13px] text-muted-foreground">{description}</p>}
      </div>
      {actions && <div className="flex max-w-full flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

export function CopyButton({
  text,
  label = "Copy",
  ariaLabel,
  className,
  iconOnly,
}: {
  text: string
  label?: string
  /** What is copied, for screen readers when the visible label is just "Copy". */
  ariaLabel?: string
  className?: string
  /** Just the icon (the label stays the button's name and its tooltip). */
  iconOnly?: boolean
}) {
  const [done, setDone] = useState(false)
  const name = ariaLabel ?? label
  if (iconOnly) {
    return (
      <Button
        type="button"
        variant="ghost"
        size="icon-xs"
        className={className}
        title={done ? "Copied" : name}
        aria-label={done ? `Copied: ${name.replace(/^Copy /, "")}` : name}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(text)
            setDone(true)
            window.setTimeout(() => setDone(false), 1500)
          } catch {
            toast.error("Could not copy to the clipboard")
          }
        }}
      >
        {done ? <Check aria-hidden /> : <Copy aria-hidden />}
      </Button>
    )
  }
  return (
    <Button
      type="button"
      variant="outline"
      size="xs"
      className={className}
      aria-label={ariaLabel ? (done ? `Copied: ${ariaLabel.replace(/^Copy /, "")}` : ariaLabel) : undefined}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text)
          setDone(true)
          window.setTimeout(() => setDone(false), 1500)
        } catch {
          toast.error("Could not copy to the clipboard")
        }
      }}
    >
      {done ? <Check /> : <Copy />}
      {done ? "Copied" : label}
    </Button>
  )
}

/** Mono key/value row used in detail sheets. */
export function Field({ label, children, mono }: { label: string; children: ReactNode; mono?: boolean }) {
  return (
    <div className="grid grid-cols-[120px_1fr] items-baseline gap-3 py-1">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className={cn("min-w-0 text-[13px] break-words", mono && "font-mono text-xs")}>{children}</dd>
    </div>
  )
}
