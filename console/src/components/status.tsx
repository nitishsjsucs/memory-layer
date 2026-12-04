import { useState } from "react"
import { ChevronDown, Eraser, FileWarning, Pause, Play, PlugZap, Radio, RefreshCw, ShieldAlert } from "lucide-react"
import { api, TRANSPORT, type ApiError, type Status } from "@/lib/api"
import { POLL_MS, refreshAppData, runAction, useAppState, useConnection, useLocked } from "@/lib/app-data"
import { fmtAgo, fmtIn, fmtNumber, fmtTime } from "@/lib/format"
import { navigate, useNow } from "@/lib/hooks"
import { useLiveState } from "@/lib/live"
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
import { ForgetDialog, type ForgetTarget } from "./forget"

export function statusTone(s: Status | null, error: ApiError | null): Tone {
  if (error) return "bad"
  if (!s) return "muted"
  if (!s.policy.valid) return "bad"
  if (s.paused) return "warn"
  if (!s.capture.ok) return "warn"
  return "ok"
}

export function statusText(s: Status | null, error: ApiError | null): string {
  if (error?.kind === "unreachable") return "memoryd offline"
  if (error?.kind === "unauthorized") return "Not authorised"
  if (error) return "Error"
  if (!s) return "Connecting…"
  if (!s.policy.valid) return "Locked: policy file error"
  if (s.paused) return s.paused_until ? `Paused until ${fmtTime(s.paused_until)}` : "Paused until you resume"
  return "Active"
}

export const LIVE_TEXT = {
  live: { text: "Live", title: "memoryd sends each change as it happens" },
  connecting: { text: "Connecting updates…", title: `Opening memoryd's event stream; checking every ${POLL_MS / 1000} s meanwhile` },
  down: { text: `Updates every ${POLL_MS / 1000} s`, title: `memoryd's event stream is down; checking every ${POLL_MS / 1000} s until it is back` },
} as const

/**
 * Whether what the console shows is live: memoryd's event stream is open, or the console is polling while it is not.
 * Hidden while memoryd itself is unreachable: the connection banner says so, and that it retries.
 */
export function LiveBadge({ className }: { className?: string }) {
  const { online } = useConnection()
  const live = useLiveState()
  if (!online) return null
  const { text, title } = LIVE_TEXT[live]
  const Icon = live === "live" ? Radio : RefreshCw
  return (
    <span
      role="status"
      title={title}
      className={cn("inline-flex items-center gap-1 whitespace-nowrap", live === "down" ? "text-warn-fg" : "text-muted-foreground", className)}
    >
      <Icon className="size-3.5 shrink-0" aria-hidden />
      {text}
    </span>
  )
}

/** "Active · 1,846 moments · 3 agents" */
export function StatusLine({ className }: { className?: string }) {
  const { error } = useConnection()
  const tone = useAppState((s) => statusTone(s.status, s.error))
  const text = useAppState((s) => statusText(s.status, s.error))
  const moments = useAppState((s) => s.status?.index.moments)
  const agents = useAppState((s) => s.status?.agents)
  return (
    <div className={cn("flex min-w-0 items-center gap-2 text-[12.5px]", className)}>
      <StatusDot tone={tone} pulse={tone === "ok"} />
      <span className="font-medium whitespace-nowrap">{text}</span>
      {moments != null && agents != null && !error && (
        <span className="truncate text-muted-foreground">
          · {fmtNumber(moments)} moments · {agents} {agents === 1 ? "agent" : "agents"}
        </span>
      )}
      <LiveBadge className="ml-auto shrink-0" />
    </div>
  )
}

export function PauseControl({
  size = "sm",
  align = "end",
  labelClassName,
  showResume = true,
}: {
  size?: "sm" | "xs"
  align?: "start" | "end"
  /** For the button's word (e.g. "sr-only" in a narrow top bar; the name stays for screen readers). */
  labelClassName?: string
  /** "resumes in 12 min" beside Resume (the top bar's status already says until when). */
  showResume?: boolean
}) {
  const { online } = useConnection()
  const paused = useAppState((s) => !!s.status?.paused)
  const until = useAppState((s) => s.status?.paused_until ?? null)
  const now = useNow(10_000)
  const disabled = !online

  if (paused) {
    return (
      <div className="flex items-center gap-2">
        {until && showResume && <span className="hidden text-xs text-muted-foreground sm:inline">resumes {fmtIn(until, now)}</span>}
        <Button
          size={size}
          onClick={() => runAction(() => api.resume(), "Resumed. Agents can ask again.")}
          disabled={disabled}
          title={until ? `Resume (paused until ${fmtTime(until)})` : "Resume"}
        >
          <Play aria-hidden />
          <span className={labelClassName}>Resume</span>
        </Button>
      </div>
    )
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size={size} disabled={disabled} title="Pause">
          <Pause aria-hidden />
          <span className={labelClassName}>Pause</span>
          <ChevronDown className="opacity-60" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align={align} className="w-56">
        <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
          Every agent request is denied, and recording and ingest stop.
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => runAction(() => api.pause(15), "Paused for 15 minutes")}>For 15 minutes</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => runAction(() => api.pause(60), "Paused for 1 hour")}>For 1 hour</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => runAction(() => api.pause(null), "Paused until you resume")}>Until I resume</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

const FORGET_CHOICES: { minutes: number; label: string }[] = [
  { minutes: 15, label: "the last 15 minutes" },
  { minutes: 60, label: "the last hour" },
  { minutes: 24 * 60, label: "the last 24 hours" },
]

/**
 * Permanently delete a recent time range from every store that holds it. Each choice opens the Forget dialog, which
 * previews what goes before anything is deleted. Any other range is chosen on the Memory timeline.
 */
export function ForgetControl({
  size = "sm",
  align = "end",
  labelClassName,
}: {
  size?: "sm" | "xs"
  align?: "start" | "end"
  /** For the button's word (e.g. "sr-only" in a narrow top bar; the name stays for screen readers). */
  labelClassName?: string
}) {
  const { online } = useConnection()
  const [target, setTarget] = useState<ForgetTarget | null>(null)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size={size} disabled={!online} title="Forget">
            <Eraser aria-hidden />
            <span className={labelClassName}>Forget</span>
            <ChevronDown className="opacity-60" aria-hidden />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align={align} className="w-64">
          <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
            Delete a stretch of time from Memory Layer and the capture service. You see what goes before anything is deleted.
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          {FORGET_CHOICES.map((c) => (
            <DropdownMenuItem key={c.minutes} onSelect={() => setTarget({ lastMinutes: c.minutes, label: c.label })}>
              Forget {c.label}…
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={() => navigate("/memory", { forget: "range" })}>Choose a time range…</DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ForgetDialog target={target} onOpenChange={(o) => !o && setTarget(null)} />
    </>
  )
}

/**
 * Above every screen while memoryd's policy file is invalid: what is wrong (the error and the file), what has stopped,
 * and that it clears by itself once the file is valid again. Not dismissible: it goes when the lock does.
 * `compact` for the menu-bar window.
 */
export function PolicyBanner({ className, compact }: { className?: string; compact?: boolean }) {
  const locked = useLocked()
  const now = useNow(30_000)
  if (!locked) return null
  return (
    <Alert role="alert" className={cn("border-bad-bd bg-bad-bg text-bad-fg", className)}>
      <FileWarning />
      <AlertTitle className="line-clamp-none">Your policy file has an error</AlertTitle>
      <AlertDescription className="min-w-0 text-bad-fg/90">
        <p className="[overflow-wrap:anywhere]">
          {locked.error ?? "It could not be read."}
          {locked.since && <span className="text-bad-fg/75"> · since {fmtAgo(locked.since, now)}</span>}
        </p>
        <p className="font-mono text-xs [overflow-wrap:anywhere]">{locked.path}</p>
        <p>
          {compact
            ? "Nothing is shared with agents or stored until you fix it."
            : "Until you fix it, nothing is shared with any agent, nothing new is stored, and Memory Layer's own agents do not start. Search, receipts, Forget and Pause still work."}{" "}
          This clears by itself once the file is valid: no restart.
        </p>
      </AlertDescription>
    </Alert>
  )
}

/** Visible error state for the whole app: memoryd unreachable, or the token was rejected. */
export function ConnectionBanner({ className, compact }: { className?: string; compact?: boolean }) {
  const { error } = useConnection()
  if (!error) return null
  const retry = (
    <Button size="xs" variant="outline" onClick={refreshAppData} className="mt-2">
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
                Start it with <code className="font-mono">uv run memoryd serve</code>. Retrying every 3 s.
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
