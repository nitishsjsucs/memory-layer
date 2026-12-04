import { useState } from "react"
import { ChevronDown, Eraser, Pause, Play, PlugZap, RefreshCw, ShieldAlert } from "lucide-react"
import { toast } from "sonner"
import { api, TRANSPORT, toApiError, type ApiError, type ForgetResult, type Status } from "@/lib/api"
import { errorText, refreshAppData, runAction, useAppState, useConnection } from "@/lib/app-data"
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
import { ConfirmDialog } from "./confirm"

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
    </div>
  )
}

export function PauseControl({ size = "sm", align = "end" }: { size?: "sm" | "xs"; align?: "start" | "end" }) {
  const { online } = useConnection()
  const paused = useAppState((s) => !!s.status?.paused)
  const until = useAppState((s) => s.status?.paused_until ?? null)
  const now = useNow(10_000)
  const disabled = !online

  if (paused) {
    return (
      <div className="flex items-center gap-2">
        {until && <span className="hidden text-xs text-muted-foreground sm:inline">resumes {fmtIn(until, now)}</span>}
        <Button size={size} onClick={() => runAction(() => api.resume(), "Resumed. Agents can ask again.")} disabled={disabled}>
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

const plural = (n: number, one: string, many = `${one}s`) => `${fmtNumber(n)} ${n === 1 ? one : many}`

/** "40 frames, 3 audio transcriptions" from memoryd's `{frames_deleted: 40, …}`. */
function countsText(c: Record<string, unknown>): string {
  const parts: string[] = []
  for (const [k, v] of Object.entries(c)) {
    const label = k.replace(/_deleted$|_removed$/, "").replace(/_/g, " ")
    if (typeof v === "number") {
      if (v) parts.push(`${fmtNumber(v)} ${label}`)
    } else if (v && typeof v === "object") {
      const inner = countsText(v as Record<string, unknown>)
      if (inner) parts.push(`${label}: ${inner}`)
    }
  }
  return parts.join(", ")
}

/** What a Forget removed, store by store, in the words of the confirmation dialog. */
export function forgetSummary(r: ForgetResult): { title: string; lines: string[]; problems: string[] } {
  const lines: string[] = []
  const problems: string[] = []
  if (r.capture) lines.push(`Capture service: ${countsText(r.capture) || "nothing to delete"}.`)
  if (r.capture_error) problems.push(`The capture service kept its copy (${r.capture_error}). Memory Layer will still never re-import it.`)
  const wf = r.index.workflow_citations
  if (wf) {
    const w: string[] = []
    if (wf.workflows) w.push(`quotes and evidence removed from ${plural(wf.workflows, "workflow")}`)
    if (wf.drafts) w.push(`${plural(wf.drafts, "agent draft or note", "agent drafts or notes")} emptied`)
    if (wf.skill_drafts) w.push(`${plural(wf.skill_drafts, "skill draft or guide", "skill drafts or guides")} deleted`)
    if (wf.agent_log) w.push("the agents' last-run log cleared")
    if (w.length) lines.push(`Workflows: ${w.join(", ")}.`)
  }
  for (const [name, c] of Object.entries(r.stores ?? {})) {
    const t = c && typeof c === "object" ? countsText(c as Record<string, unknown>) : typeof c === "number" ? String(c) : ""
    if (t) lines.push(`${name.replace(/_/g, " ")}: ${t}.`)
  }
  for (const [name, msg] of Object.entries(r.errors ?? {})) problems.push(`${name.replace(/_/g, " ")} failed: ${msg}`)
  return { title: `Forgot ${plural(r.index.moments, "moment")}`, lines, problems }
}

async function runForget(minutes: number) {
  try {
    const r = await api.forget(minutes)
    const { title, lines, problems } = forgetSummary(r)
    const all = [...problems, ...lines, `Receipt #${r.receipt_id} records the range and these counts.`]
    const description = (
      <div className="space-y-0.5">
        {all.map((l) => (
          <p key={l}>{l}</p>
        ))}
      </div>
    )
    if (problems.length) {
      // A store that failed may still hold content from this range: the owner must see it until they dismiss it.
      toast.error(`${title}, but not everything could be deleted`, { description, duration: Infinity })
    } else {
      toast.success(title, { description, duration: 10_000 })
    }
  } catch (e) {
    toast.error(`Forget failed: ${errorText(toApiError(e))}`, { duration: Infinity })
  } finally {
    refreshAppData()
  }
}

/** Permanently delete a recent time range from every store that holds it, after a confirmation that lists them. */
export function ForgetControl({ size = "sm", align = "end" }: { size?: "sm" | "xs"; align?: "start" | "end" }) {
  const { online } = useConnection()
  const [choice, setChoice] = useState<(typeof FORGET_CHOICES)[number]>(FORGET_CHOICES[0])
  const [open, setOpen] = useState(false)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="outline" size={size} disabled={!online}>
            <Eraser />
            Forget
            <ChevronDown className="opacity-60" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align={align} className="w-60">
          <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
            Delete a recent stretch from Memory Layer and the capture service. This cannot be undone.
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          {FORGET_CHOICES.map((c) => (
            <DropdownMenuItem
              key={c.minutes}
              onSelect={() => {
                setChoice(c)
                setOpen(true)
              }}
            >
              Forget {c.label}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Forget ${choice.label}?`}
        confirmLabel="Forget"
        cancelLabel="Keep it"
        destructive
        onConfirm={() => void runForget(choice.minutes)}
      >
        <p>Everything from {choice.label} is deleted for good:</p>
        <ul className="list-disc space-y-0.5 pl-5">
          <li>the moments in Memory Layer's index: screen text, audio transcripts and input</li>
          <li>the capture service's recordings for that time: screenshots, audio and their text</li>
          <li>quotes and evidence from that time in your workflows, and in their earlier versions</li>
          <li>the workflow agents' drafts that cite it, and their notes that could cover it</li>
          <li>sessions you starred inside it</li>
          <li>skill drafts and guides built from the workflows it changes</li>
          <li>the content of the workflow agents' last-run log</li>
        </ul>
        <p>
          It does not touch skills you already installed into an agent's folder; delete those files yourself if you want
          them gone. A running workflow agents update is stopped first, and you can resume it.
        </p>
        <p>Memory Layer never re-imports this time range. A receipt records the range and the counts, none of the content.</p>
      </ConfirmDialog>
    </>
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
