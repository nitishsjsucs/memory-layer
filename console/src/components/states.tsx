// The loading, error and "not current" states every panel shows. Empty states are `EmptyState` in ./bits.
import type { ReactNode } from "react"
import { FileWarning, Loader2, RefreshCw, TriangleAlert, type LucideIcon } from "lucide-react"
import type { ApiError } from "@/lib/api"
import { useConnection } from "@/lib/app-data"
import { fmtTime } from "@/lib/format"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"

/** A panel's first load: placeholder rows, announced once to screen readers. */
export function LoadingRows({ rows = 4, className, label = "Loading" }: { rows?: number; className?: string; label?: string }) {
  return (
    <div role="status" aria-label={label} className={cn("space-y-2 p-3", className)}>
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="h-10 animate-pulse rounded-md bg-muted/70" />
      ))}
    </div>
  )
}

/** A centred spinner with a word, for panels whose shape isn't a list. */
export function LoadingBlock({ label = "Loading…", className }: { label?: string; className?: string }) {
  return (
    <div role="status" className={cn("flex items-center justify-center gap-2 px-6 py-10 text-xs text-muted-foreground", className)}>
      <Loader2 className="size-4 animate-spin" aria-hidden /> {label}
    </div>
  )
}

/** A panel that could not load, or that memoryd refused because its policy file is invalid. Offers Retry when it can. */
export function ErrorBlock({
  title,
  error,
  onRetry,
  icon: Icon = TriangleAlert,
  className,
}: {
  title: string
  error: ApiError | string | null
  onRetry?: () => void
  icon?: LucideIcon
  className?: string
}) {
  const message = typeof error === "string" ? error : error?.message
  if (typeof error !== "string" && error?.kind === "locked") Icon = FileWarning // it clears by itself once the file is fixed
  return (
    <div role="alert" className={cn("flex flex-col items-center justify-center gap-1.5 px-6 py-10 text-center", className)}>
      <span className="mb-1 grid size-9 place-items-center rounded-full border border-bad-bd bg-bad-bg">
        <Icon className="size-4 text-bad-fg" aria-hidden />
      </span>
      <p className="text-[13px] font-medium">{title}</p>
      {message && <p className="max-w-sm text-xs text-muted-foreground">{message}</p>}
      {onRetry && (
        <Button size="xs" variant="outline" className="mt-1" onClick={onRetry}>
          <RefreshCw /> Retry
        </Button>
      )}
    </div>
  )
}

export interface StaleInput {
  data?: unknown
  stale: boolean
  loading: boolean
  error: ApiError | null
  updatedAt?: number | null
  reload?: () => void
}

/**
 * Says when what is on screen is not current, and why: newer results are loading, the last refresh failed, or
 * memoryd is offline. Renders nothing when the panel is current.
 */
export function StaleNote({ state, className }: { state: StaleInput; className?: string }) {
  const { online, booting } = useConnection()
  const hasData = state.data !== undefined ? state.data !== null : state.stale
  if (!hasData) return null
  const at = state.updatedAt ? ` from ${fmtTime(state.updatedAt)}` : ""
  let body: ReactNode = null
  if (!online && !booting) {
    body = (
      <>
        <TriangleAlert className="size-3.5" aria-hidden /> memoryd is offline · showing what was loaded{at}
      </>
    )
  } else if (state.stale && state.loading) {
    body = (
      <>
        <Loader2 className="size-3.5 animate-spin" aria-hidden /> Updating…
      </>
    )
  } else if (state.stale && state.error) {
    body = (
      <>
        <TriangleAlert className="size-3.5" aria-hidden />
        <span className="truncate" title={state.error.message}>
          Couldn't refresh · showing what was loaded{at}
        </span>
        {state.reload && (
          <button type="button" className="shrink-0 font-medium underline underline-offset-2" onClick={state.reload}>
            Retry
          </button>
        )}
      </>
    )
  }
  return (
    <span
      role="status"
      className={cn(
        "inline-flex min-w-0 items-center gap-1.5 text-xs",
        body && !(state.stale && state.loading && online) ? "text-warn-fg" : "text-muted-foreground",
        className,
      )}
    >
      {body}
    </span>
  )
}
