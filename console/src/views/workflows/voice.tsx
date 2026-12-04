// "Answer with voice" in the questions panel: record, send to memoryd (which has the capture service on this Mac
// transcribe it), then have memoryd match the transcript to the open questions. The answers it could check go into the
// question boxes for review (questions.tsx); nothing is saved until the owner presses Save there.
import { useCallback, useEffect, useRef, useState } from "react"
import { Loader2, Mic, Square, X } from "lucide-react"
import { toApiError } from "@/lib/api"
import { uploadRecording, voiceApi, VoiceError, type VoiceFill } from "@/lib/api/voice"
import { hasSeen, setSeen } from "@/lib/ack"
import { useConnection } from "@/lib/app-data"
import { useAsync } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { useVoiceRecorder, type RecorderProblem } from "./use-voice-recorder"

type Flow =
  | { step: "idle" }
  | { step: "notice" }
  | { step: "uploading" }
  | { step: "transcribing" }
  | { step: "filling"; transcript: string; sample: boolean }
  | { step: "done"; transcript: string; sample: boolean; fill: VoiceFill; applied: number; hitLimit: boolean }
  | { step: "failed"; message: string; transcript?: string; sample?: boolean }

const MIC_WORDS: Record<RecorderProblem, string> = {
  denied:
    "Microphone access was refused, so nothing was recorded. Allow the microphone for this page (and for the app in System Settings → Privacy & Security → Microphone) to answer by voice. You can still type your answers.",
  absent: "No microphone was found, so nothing was recorded. You can still type your answers.",
  busy: "The microphone is in use by another app, so nothing was recorded. You can still type your answers.",
  unsupported: "This window cannot record audio, so voice answers are not available here. You can still type your answers.",
  ended: "The microphone stopped while recording. Nothing was sent. You can try again or type your answers.",
  failed: "Recording failed, so nothing was sent. You can try again or type your answers.",
}

const DROP_WORDS: Record<string, string> = {
  quote_not_in_transcript: "its quote is not in what you said",
  not_an_open_question: "it answered a question that is not open here",
  duplicate: "it answered a question twice",
  empty_answer: "it was empty",
  malformed: "it was not a complete answer",
  too_many: "there were too many answers",
}

const MASK_WORDS: Record<string, string> = { CARD: "card number", API_KEY: "key", EMAIL: "email address", PHONE: "phone number" }

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`
}

function noticeKey(notice: string): string {
  let h = 5381
  for (let i = 0; i < notice.length; i++) h = ((h * 33) ^ notice.charCodeAt(i)) >>> 0
  return `voice-notice.${h.toString(36)}`
}

function modelName(m: string): string {
  return m ? m[0].toUpperCase() + m.slice(1) : "the model"
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`
}

/**
 * `askable`: the open questions voice may fill (those the owner has not typed an answer to). `apply` puts checked
 * answers into the boxes and says how many it placed; `discard` takes every voice answer back out.
 */
export function VoiceAnswers({
  workflowId,
  askable,
  apply,
  discard,
}: {
  workflowId: string
  askable: string[]
  apply: (fill: VoiceFill) => number
  discard: () => void
}) {
  const { online } = useConnection()
  const status = useAsync(() => voiceApi.voiceStatus(), [], { enabled: online })
  const st = status.data
  const [flow, setFlow] = useState<Flow>({ step: "idle" })
  const request = useRef<AbortController | null>(null)
  const round = useRef(0) // a newer round (or Cancel) makes an older round's late answers go nowhere
  const stopButton = useRef<HTMLButtonElement>(null)
  const askableRef = useRef(askable)
  askableRef.current = askable

  const fill = useCallback(
    async (transcript: string, sample: boolean, hitLimit: boolean, mine: number) => {
      setFlow({ step: "filling", transcript, sample })
      try {
        const out = await voiceApi.fillFromVoice(workflowId, transcript, askableRef.current)
        if (mine !== round.current) return
        setFlow({ step: "done", transcript, sample, fill: out, applied: apply(out), hitLimit })
      } catch (e) {
        if (mine !== round.current) return
        setFlow({ step: "failed", message: toApiError(e).message, transcript, sample })
      }
    },
    [apply, workflowId],
  )

  const transcribed = useCallback(
    (transcript: string, sample: boolean, hitLimit: boolean, mine: number) => {
      if (!transcript.trim()) {
        setFlow({ step: "failed", message: "Nothing was heard in the recording. Check the microphone, then try again." })
        return
      }
      void fill(transcript, sample, hitLimit, mine)
    },
    [fill],
  )

  const onRecorded = useCallback(
    async (blob: Blob, hitLimit: boolean) => {
      const mine = ++round.current
      if (st && blob.size > st.limits.bytes) {
        setFlow({ step: "failed", message: "The recording is larger than memoryd accepts, so it was not sent. Try a shorter answer." })
        return
      }
      if (!blob.size) {
        setFlow({ step: "failed", message: "The recording is empty, so nothing was sent. Check the microphone, then try again." })
        return
      }
      const ctl = new AbortController()
      request.current = ctl
      setFlow({ step: "uploading" })
      try {
        const t = await uploadRecording(blob, workflowId, {
          signal: ctl.signal,
          onSent: () => {
            if (mine === round.current) setFlow({ step: "transcribing" })
          },
        })
        if (mine !== round.current) return
        transcribed(t.transcript, t.sample, hitLimit, mine)
      } catch (e) {
        if (mine !== round.current || (e instanceof DOMException && e.name === "AbortError")) return
        setFlow({ step: "failed", message: e instanceof VoiceError ? e.message : "The recording could not be sent." })
      } finally {
        if (request.current === ctl) request.current = null
      }
    },
    [st, transcribed, workflowId],
  )

  const maxSeconds = st?.limits.seconds ?? 120
  const rec = useVoiceRecorder(maxSeconds, (blob, hitLimit) => void onRecorded(blob, hitLimit))
  const recording = rec.phase !== "idle"
  const working = flow.step === "uploading" || flow.step === "transcribing" || flow.step === "filling"

  useEffect(() => {
    if (rec.phase === "recording") stopButton.current?.focus()
  }, [rec.phase])

  const begin = () => {
    if (!st) return
    setSeen(noticeKey(st.notice))
    round.current++
    rec.clearProblem()
    setFlow({ step: "idle" })
    void rec.start()
  }
  const press = () => {
    if (!st) return
    if (hasSeen(noticeKey(st.notice))) begin()
    else setFlow({ step: "notice" })
  }
  const cancel = () => {
    round.current++
    request.current?.abort()
    request.current = null
    if (recording) rec.cancel()
    setFlow({ step: "idle" })
  }
  const sample = async () => {
    const mine = ++round.current
    rec.clearProblem()
    setFlow({ step: "transcribing" })
    try {
      const t = await voiceApi.demoVoiceTranscribe()
      if (mine === round.current) transcribed(t.transcript, t.sample, false, mine)
    } catch (e) {
      if (mine === round.current) setFlow({ step: "failed", message: toApiError(e).message })
    }
  }
  const discardAll = () => {
    round.current++
    discard()
    setFlow({ step: "idle" })
  }

  if (!askable.length && flow.step === "idle" && !recording) return null

  const unavailable = st && !st.available
  const live =
    rec.phase === "starting"
      ? "Asking for the microphone…"
      : rec.phase === "recording"
        ? "Recording. Answer any of the questions, then press Stop."
        : flow.step === "uploading"
          ? "Sending the recording to memoryd…"
          : flow.step === "transcribing"
            ? st?.sample
              ? "The sample capture service is answering with its sample transcript…"
              : "The capture service on this Mac is transcribing the recording…"
            : flow.step === "filling"
              ? "Matching what you said to the questions…"
              : flow.step === "done"
                ? doneWords(flow.fill, flow.applied)
                : ""

  return (
    <div
      className="mt-3 rounded-lg border bg-background/60 px-3 py-2.5"
      role="group"
      aria-label="Answer with voice"
      onKeyDown={(e) => {
        if (e.key === "Escape" && (recording || working)) {
          e.preventDefault()
          cancel()
        }
      }}
    >
      <p className="sr-only" role="status" aria-live="polite">
        {live}
      </p>

      {/* idle: the button, and why voice is off when it is */}
      {!recording && !working && flow.step !== "notice" && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={!online || !st || !!unavailable || !askable.length}
            aria-describedby={unavailable ? "wf-voice-off" : undefined}
            onClick={press}
          >
            <Mic aria-hidden /> {flow.step === "done" || flow.step === "failed" ? "Record again" : "Answer with voice"}
          </Button>
          {st?.sample && st.available && (
            <Button size="sm" variant="ghost" disabled={!online || !askable.length} onClick={() => void sample()}>
              Use the sample recording
            </Button>
          )}
          {!st && !status.error && <span className="text-xs text-muted-foreground">Checking voice answers…</span>}
          {status.error && !st && (
            <span className="text-xs text-muted-foreground">Voice answers are unavailable: {status.error.message}</span>
          )}
          {unavailable && (
            <>
              <span id="wf-voice-off" className="text-xs text-muted-foreground">
                {st.problem}
              </span>
              <Button size="xs" variant="ghost" disabled={!online} onClick={status.reload}>
                Check again
              </Button>
            </>
          )}
          {!unavailable && st && flow.step === "idle" && !rec.problem && (
            <span className="text-xs text-muted-foreground">
              Up to {plural(Math.round(st.limits.seconds / 60), "minute")}. Nothing is saved until you press Save.
            </span>
          )}
        </div>
      )}

      {/* before the first recording: where the audio goes */}
      {flow.step === "notice" && st && (
        <div className="space-y-2">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">Where your recording goes</p>
          <p className="text-[12.5px]">{st.notice}</p>
          <p className="text-[12.5px] text-muted-foreground">
            {st.sample
              ? "Then the sandbox's sample fill, written by hand, stands in for the model and matches the sample transcript to the questions. "
              : `Then memoryd sends the transcript (masked like memory) and the questions to Claude ${modelName(st.model)} to match your words to them, and leaves a receipt. `}
            memoryd keeps only answers whose words it finds in the transcript, and you review each one before anything is saved.
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={begin}>
              <Mic aria-hidden /> Start recording
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setFlow({ step: "idle" })}>
              Not now
            </Button>
          </div>
        </div>
      )}

      {/* recording: a label and the countdown, not only the meter */}
      {recording && (
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            {rec.phase === "starting" ? (
              <span className="inline-flex items-center gap-1.5 text-[12.5px]">
                <Loader2 className="size-3.5 animate-spin" aria-hidden /> Asking for the microphone…
              </span>
            ) : (
              <>
                <span className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-bad-fg">
                  <span className="size-2 animate-pulse rounded-full bg-bad-dot" aria-hidden /> Recording
                </span>
                <span className="tabular text-[12.5px] text-muted-foreground">{clock(rec.remaining)} left</span>
                <meter
                  aria-label="Microphone level"
                  min={0}
                  max={1}
                  value={rec.level}
                  className="h-2 w-24"
                />
              </>
            )}
            <Button ref={stopButton} size="sm" disabled={rec.phase !== "recording"} onClick={rec.stop}>
              <Square className="fill-current" aria-hidden /> Stop
            </Button>
            <Button size="sm" variant="ghost" onClick={cancel}>
              <X aria-hidden /> Cancel
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            Answer any of the questions above, in any order. Stop sends the recording; Cancel (or Escape) throws it away.
          </p>
        </div>
      )}

      {/* uploading, transcribing, filling */}
      {working && (
        <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
          <span>{live}</span>
          <Button size="sm" variant="ghost" onClick={cancel}>
            Cancel
          </Button>
        </div>
      )}

      {rec.problem && !recording && (
        <p role="alert" className="mt-2 text-[12.5px] text-bad-fg">
          {MIC_WORDS[rec.problem]}
        </p>
      )}

      {flow.step === "failed" && (
        <div className="mt-2 space-y-2">
          <p role="alert" className="text-[12.5px] text-bad-fg">
            {flow.message}
          </p>
          {flow.transcript && (
            <Button size="sm" variant="outline" onClick={() => void fill(flow.transcript!, !!flow.sample, false, ++round.current)}>
              Try matching again
            </Button>
          )}
        </div>
      )}

      {flow.step === "done" && (
        <div className="mt-2 space-y-1.5 text-[12.5px]">
          <p>
            {doneWords(flow.fill, flow.applied)}
            {flow.hitLimit && " Recording stopped at the time limit."}
          </p>
          {flow.fill.dropped.total > 0 && (
            <p className="text-muted-foreground">
              memoryd dropped {plural(flow.fill.dropped.total, "proposed answer")} it could not check:{" "}
              {Object.entries(flow.fill.dropped.reasons)
                .map(([why, n]) => `${n} because ${DROP_WORDS[why] ?? why.replace(/_/g, " ")}`)
                .join("; ")}
              .
            </p>
          )}
          {Object.keys(flow.fill.masked).length > 0 && (
            <p className="text-muted-foreground">
              Masked before the model saw it:{" "}
              {Object.entries(flow.fill.masked)
                .map(([t, n]) => plural(n, MASK_WORDS[t] ?? t.toLowerCase()))
                .join(", ")}
              .
            </p>
          )}
          <p className="text-xs text-muted-foreground">
            {flow.fill.recorded
              ? "The sandbox's sample fill (written by hand) stood in for the model; nothing was sent to one."
              : `Matched by Claude ${modelName(flow.fill.model ?? "")}.`}{" "}
            {flow.fill.receipt_id != null && <>Receipt #{flow.fill.receipt_id}.</>}
          </p>
          <div className="flex flex-wrap gap-2">
            {flow.applied > 0 && (
              <Button size="sm" variant="ghost" onClick={discardAll}>
                Discard voice answers
              </Button>
            )}
          </div>
        </div>
      )}

      {(flow.step === "filling" || flow.step === "done" || (flow.step === "failed" && flow.transcript)) && (
        <details className="mt-2" open={flow.step !== "done" || flow.applied === 0}>
          <summary className="cursor-pointer text-xs font-medium text-muted-foreground">
            What was heard{flow.sample ? " (the sandbox's sample transcript)" : ""}
          </summary>
          <blockquote className="mt-1 border-l-2 pl-2 text-[12.5px] whitespace-pre-wrap">
            {flow.transcript}
          </blockquote>
          <p className="mt-1 text-xs text-muted-foreground">
            Kept only in this window. memoryd keeps none of it; only answers you save are kept.
          </p>
        </details>
      )}
    </div>
  )
}

function doneWords(fill: VoiceFill, applied: number): string {
  const asked = fill.questions.length
  if (!fill.answers.length) return "Nothing you said clearly answered these questions. Your words are below; you can type answers instead."
  const lost = fill.answers.length - applied
  return (
    `Filled ${applied} of ${plural(asked, "question")} from what you said. Review them above, then Save.` +
    (lost > 0 ? ` ${plural(lost, "answer")} went unused because you typed in that box meanwhile.` : "")
  )
}
