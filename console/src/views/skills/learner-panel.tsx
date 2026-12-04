// The skill learner's card on the Skills screen: its switch, schedule, model, last run with what it cost, and its receipts.
import { useState } from "react"
import { Loader2, Play, ReceiptText, Square, TriangleAlert } from "lucide-react"
import { api, sampleRunLabel, type RoutineRun, type SkillLearner } from "@/lib/api"
import { hasSeen, setSeen } from "@/lib/ack"
import { runAction, useAppState, useConnection, usePolicy } from "@/lib/app-data"
import { fmtAgo, fmtIn, fmtNumber, fmtWhen } from "@/lib/format"
import { href, useNow } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Pill, SectionLabel, type Tone } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"

const SCHEDULES: { value: string; label: string }[] = [
  { value: "every 6h", label: "Every 6 hours" },
  { value: "every 12h", label: "Every 12 hours" },
  { value: "daily", label: "Once a day" },
  { value: "weekly", label: "Once a week" },
  { value: "manual", label: "Only when I start it" },
]

const RUN_STATE: Record<RoutineRun["state"], { label: string; tone: Tone }> = {
  running: { label: "Running", tone: "warn" },
  finished: { label: "Finished", tone: "ok" },
  failed: { label: "Failed", tone: "bad" },
  timed_out: { label: "Timed out", tone: "bad" },
  stopped: { label: "Stopped", tone: "muted" },
}

// Asked once on this Mac before the learner first runs (the console's local storage, never sent to memoryd).
const ACK = "skill-learner-send"

/** What the learner reads and sends where, from its grant in the policy when the policy has one. */
function SendExplainer() {
  const grant = usePolicy()?.grants.ml_skill_learner?.find((g) => g.purpose === "skill_learning")
  const days = grant ? grant.lookback_hours / 24 : 7
  return (
    <>
      <p>
        The skill learner is Claude Code with the Haiku model, run on this Mac with <b className="text-foreground">your own Claude Code login</b>{" "}
        and connected only to memoryd.
      </p>
      <p>
        It reads your captured screen text and typed text through Memory Layer, inside its own grant
        {grant
          ? ` (up to ${fmtNumber(days)} days back, ${grant.max_items} moments and ${fmtNumber(grant.max_chars)} characters a read)`
          : ""}
        , masked the same way. What that releases is <b className="text-foreground">sent to Claude</b> so it can look for a method you repeat.
        It does not read other AI tools' chat histories.
      </p>
      <p>Each run saves at most one draft. Nothing is installed into an agent's folder until you install it. Every read writes a receipt.</p>
      <p className="text-xs">You're asked once on this Mac.</p>
    </>
  )
}

export function LearnerPanel({ learner, onChanged }: { learner: SkillLearner; onChanged: () => void }) {
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const now = useNow(30_000)
  const [busy, setBusy] = useState<"switch" | "run" | "stop" | "schedule" | "replay" | null>(null)
  const [asking, setAsking] = useState<null | (() => void)>(null)

  if (!learner.available) {
    return (
      <section aria-labelledby="sk-learner" className="rounded-xl border bg-card p-4 shadow-xs">
        <SectionLabel>
          <span id="sk-learner">Skill learner</span>
        </SectionLabel>
        <p role="alert" className="mt-2 flex items-start gap-1.5 text-[12.5px] text-bad-fg">
          <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
          The skill learner is not loaded: {learner.refused}
        </p>
      </section>
    )
  }

  const act = async (kind: NonNullable<typeof busy>, fn: () => Promise<unknown>, success?: string) => {
    setBusy(kind)
    await runAction(fn, success)
    setBusy(null)
    invalidate("routine")
    onChanged()
  }
  const guard = (start: () => void) => (hasSeen(ACK) ? start() : setAsking(() => start))
  const running = learner.state === "running"
  const run = learner.last_run
  const sampleLabel = sampleRunLabel(learner.sample) // from the fixture itself: "sample run" unless it was recorded
  const schedules = SCHEDULES.some((s) => s.value === learner.schedule)
    ? SCHEDULES
    : [...SCHEDULES, { value: learner.schedule, label: learner.schedule }]

  return (
    <section aria-labelledby="sk-learner" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={running ? <Pill tone="warn" dot>Running</Pill> : undefined}>
        <span id="sk-learner">Skill learner</span>
      </SectionLabel>
      <p className="mt-1 text-xs text-muted-foreground">{learner.description}</p>

      <div className="mt-3 flex items-start gap-3 text-[12.5px]">
        <Switch
          id="sk-on"
          checked={learner.on}
          disabled={!online || busy !== null}
          onCheckedChange={(v) =>
            v
              ? guard(() => void act("switch", () => api.switchSkillLearner(true), "The skill learner is on"))
              : void act("switch", () => api.switchSkillLearner(false), "The skill learner is off")
          }
          aria-describedby="sk-on-help"
          className="mt-0.5"
        />
        <span>
          <label htmlFor="sk-on" className="font-medium">
            Learn skills on a schedule
          </label>
          <span id="sk-on-help" className="block text-muted-foreground">
            Off until you turn it on. While on, it runs on the schedule below while memoryd runs; turning it off stops a run and revokes
            its access.
            {learner.on && learner.next_due ? ` Next run ${fmtIn(learner.next_due, now)}.` : ""}
          </span>
        </span>
      </div>

      <div className="mt-3 grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-2 text-[12.5px]">
        <label id="sk-schedule" className="text-muted-foreground">
          Schedule
        </label>
        <Select
          value={learner.schedule}
          disabled={!online || busy !== null}
          onValueChange={(v) => v !== learner.schedule && void act("schedule", () => api.setSkillLearnerSchedule(v), "Schedule saved")}
        >
          <SelectTrigger size="sm" aria-labelledby="sk-schedule" className="h-7 w-full text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {schedules.map((s) => (
              <SelectItem key={s.value} value={s.value} className="text-xs">
                {s.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <span className="text-muted-foreground">Model</span>
        <span className="capitalize">{learner.model}</span>
        <span className="text-muted-foreground">Time limit</span>
        <span>{fmtNumber(learner.timeout_s)} seconds a run</span>
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {running ? (
          <Button size="xs" variant="outline" disabled={!online || busy !== null} onClick={() => void act("stop", api.stopSkillLearner)}>
            {busy === "stop" ? <Loader2 className="animate-spin" aria-hidden /> : <Square aria-hidden />} Stop
          </Button>
        ) : (
          <Button size="xs" disabled={!online || busy !== null} onClick={() => guard(() => void act("run", api.startSkillLearner, "Started"))}>
            {busy === "run" ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} Run now
          </Button>
        )}
        {demo && !running && (
          <Button
            size="xs"
            variant="outline"
            disabled={!online || busy !== null}
            onClick={() => void act("replay", () => api.replaySkillLearner(), `Replaying the ${sampleLabel}`)}
          >
            {busy === "replay" ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} Replay the {sampleLabel}
          </Button>
        )}
      </div>
      {demo && (
        <p className="mt-1.5 text-xs text-muted-foreground">
          Sandbox: the {sampleLabel} replays a learner's tool calls on the sample week through its own token and checks. No model runs.
          {learner.sample?.made === "recorded"
            ? ` It was recorded from a real run${learner.sample.model ? ` of Claude ${learner.sample.model}` : ""}.`
            : " It was written by hand in the shape a run takes, not recorded from a model."}
        </p>
      )}

      <LastRun run={run} replayLabel={sampleLabel} />
      <p className="mt-2 flex items-center gap-1.5 text-xs">
        <ReceiptText className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
        <a href={href("/receipts", { agent: learner.client_id })} className="item-link underline">
          The skill learner's receipts
        </a>
      </p>

      <ConfirmDialog
        open={asking !== null}
        onOpenChange={(o) => !o && setAsking(null)}
        title="Let the skill learner read your work?"
        confirmLabel="Continue"
        onConfirm={() => {
          setSeen(ACK)
          const start = asking
          setAsking(null)
          start?.()
        }}
      >
        <SendExplainer />
      </ConfirmDialog>
    </section>
  )
}

function LastRun({ run, replayLabel }: { run: RoutineRun | null; replayLabel: string }) {
  if (!run) return <p className="mt-3 text-xs text-muted-foreground">It has not run yet.</p>
  const st = RUN_STATE[run.state] ?? { label: run.state, tone: "muted" as Tone }
  const c = run.cost
  const tokens = c && (c.input_tokens != null || c.output_tokens != null) ? (c.input_tokens ?? 0) + (c.output_tokens ?? 0) : null
  return (
    <div className="mt-3 space-y-1 rounded-lg border bg-muted/30 px-3 py-2 text-xs" aria-label="Last run">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">Last run</span>
        <Pill tone={st.tone}>{st.label}</Pill>
        <span className="text-muted-foreground" title={fmtWhen(run.started_at)}>
          {run.finished_at ? fmtAgo(run.finished_at) : run.started_at ? `started ${fmtAgo(run.started_at)}` : ""}
        </span>
      </div>
      <p className="text-muted-foreground">
        {run.trigger === "schedule" ? "On schedule" : run.trigger === "demo" ? `Replay of the ${replayLabel}` : "Started by you"} ·{" "}
        {fmtNumber(run.calls)} tool {run.calls === 1 ? "call" : "calls"}
        {c?.usd != null ? ` · about $${c.usd.toFixed(3)}` : ""}
        {tokens != null ? ` · ${fmtNumber(tokens)} tokens` : ""}
        {!c ? " · no cost reported (replayed or scripted runs have none)" : ""}
      </p>
      {run.note && <p className="text-foreground">{run.note}</p>}
      {run.error && <p className="text-bad-fg">{run.error}</p>}
    </div>
  )
}
