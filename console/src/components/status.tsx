import { ChevronDown, Pause, Play, PlugZap, RefreshCw, ShieldAlert } from "lucide-react"
import { api, TRANSPORT, type ApiError, type Status } from "@/lib/api"
import { useAction, useAppData } from "@/lib/app-data"
import { fmtIn, fmtNumber, fmtTime } from "@/lib/format"
import { useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { StatusDot, type Tone } from "./bits"

export function statusTone(s: Status | null, error: ApiError | null): Tone {
  if (error) return "bad"
  if (!s) return "muted"
  if (s.paused) return "warn"
  if (!s.capture.ok) return "warn"
  return "ok"
}

export function statusText(s: Status | null, error: ApiError | null): string {
  if (error?.kind === "unreachable") return "memoryd offline"
  if (error?.kind === "unauthorized") return "Not authorised"
  if (error) return "Error"
  if (!s) return "Connecting…"
  if (s.paused) return s.paused_until ? `Paused until ${fmtTime(s.paused_until)}` : "Paused until you resume"
  return "Active"
}

/** "Active · 1,846 moments · 3 agents" */
export function StatusLine({ className }: { className?: string }) {
  const { status, error } = useAppData()
  useNow(10_000)
  const tone = statusTone(status, error)
  return (
    <div className={cn("flex min-w-0 items-center gap-2 text-[12.5px]", className)}>
      <StatusDot tone={tone} pulse={tone === "ok"} />
      <span className="font-medium whitespace-nowrap">{statusText(status, error)}</span>
      {status && !error && (
        <span className="truncate text-muted-foreground">
          · {fmtNumber(status.index.moments)} moments · {status.agents} {status.agents === 1 ? "agent" : "agents"}
        </span>
      )}
    </div>
  )
}

export function PauseControl({ size = "sm", align = "end" }: { size?: "sm" | "xs"; align?: "start" | "end" }) {
  const { status, error } = useAppData()
  const act = useAction()
  const now = useNow(10_000)
  const disabled = !status || !!error

  if (status?.paused) {
    return (
      <div className="flex items-center gap-2">
        {status.paused_until && (
          <span className="hidden text-xs text-muted-foreground sm:inline">resumes {fmtIn(status.paused_until, now)}</span>
        )}
        <Button size={size} onClick={() => act(() => api.resume(), "Resumed. Agents can ask again.")} disabled={disabled}>
          <Play />
          Resume
        </Button>
      </div>
    )
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size={size} disabled={disabled}>
          <Pause />
          Pause
          <ChevronDown className="opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align={align} className="w-56">
        <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
          Every agent request is denied and capture ingest stops.
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => act(() => api.pause(15), "Paused for 15 minutes")}>For 15 minutes</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => act(() => api.pause(60), "Paused for 1 hour")}>For 1 hour</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => act(() => api.pause(null), "Paused until you resume")}>Until I resume</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** Visible error state for the whole app: memoryd unreachable, or the token was rejected. */
export function ConnectionBanner({ className, compact }: { className?: string; compact?: boolean }) {
  const { error, refresh } = useAppData()
  if (!error) return null
  const retry = (
    <Button size="xs" variant="outline" onClick={refresh} className="mt-2">
      <RefreshCw />
      Retry now
    </Button>
  )
  if (error.kind === "unreachable") {
    return (
      <Alert variant="destructive" className={cn("border-bad-bd bg-bad-bg text-bad-fg", className)}>
        <PlugZap />
        <AlertTitle>memoryd isn't reachable</AlertTitle>
        <AlertDescription className="text-bad-fg/90">
          <p>
            {error.message.includes("127.0.0.1") ? `${error.message}.` : "The console can't connect to memoryd on 127.0.0.1."}
            {!compact && (
              <>
                {" "}
                Start it with <code className="font-mono">uv run memoryd serve</code> (or <code className="font-mono">memoryd dev</code>), or
                open the console with <code className="font-mono">?mock=1</code> to use sample data. Retrying every 3 s.
              </>
            )}
          </p>
          {retry}
        </AlertDescription>
      </Alert>
    )
  }
  if (error.kind === "unauthorized") {
    return (
      <Alert variant="destructive" className={cn("border-bad-bd bg-bad-bg text-bad-fg", className)}>
        <ShieldAlert />
        <AlertTitle>memoryd rejected the console token (401)</AlertTitle>
        <AlertDescription className="text-bad-fg/90">
          <p>
            {error.tokenMissing
              ? TRANSPORT === "tauri"
                ? "No console token file. memoryd writes ~/.memorylayer/run/console.token when it starts."
                : "The dev proxy found no token file at $MEMORYLAYER_HOME/run/console.token (default ~/.memorylayer). memoryd writes it when it starts. For memoryd dev, run the console with MEMORYLAYER_HOME=~/.memorylayer-dev."
              : "memoryd rewrites the console token every time it starts. If another memoryd is running, or the console reads a different MEMORYLAYER_HOME than memoryd uses, point them at the same folder and retry."}
          </p>
          {retry}
        </AlertDescription>
      </Alert>
    )
  }
  return (
    <Alert variant="destructive" className={cn("border-bad-bd bg-bad-bg text-bad-fg", className)}>
      <ShieldAlert />
      <AlertTitle>memoryd returned an error</AlertTitle>
      <AlertDescription className="text-bad-fg/90">
        <p>{error.message}</p>
        {retry}
      </AlertDescription>
    </Alert>
  )
}
