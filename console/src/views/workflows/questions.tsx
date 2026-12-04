import { useCallback, useRef, useState } from "react"
import { MessageSquareText, Mic, Undo2 } from "lucide-react"
import { api, type CatalogWorkflow } from "@/lib/api"
import type { VoiceFill } from "@/lib/api/voice"
import { runAction, useConnection } from "@/lib/app-data"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { SectionLabel } from "@/components/bits"
import { VoiceAnswers } from "./voice"

/** memoryd appends the owner's answers to their correction under this line. */
const ANSWERS_HEADER = "Workflow answers (user supplied):"

/** An answer that came from the owner's voice: the words memoryd found it in, and what the box held before. */
interface VoiceMark {
  quote: string
  before: string
}

export function Questions({ w, onChanged }: { w: CatalogWorkflow; onChanged: () => void }) {
  const { online } = useConnection()
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [voice, setVoice] = useState<Record<string, VoiceMark>>({})
  const [voiceRound, setVoiceRound] = useState(0) // a new round drops the last transcript (after Save)
  const [note, setNote] = useState("")
  const [base, answered] = (w.userCorrection ?? "").split(ANSWERS_HEADER)
  const questions = w.openQuestions
  const filled = Object.entries(answers).filter(([, a]) => a.trim())
  const current = useRef({ answers, voice })
  current.current = { answers, voice }

  // Voice may fill a box that is empty or that voice filled; never one the owner typed in.
  const askable = questions.filter((q) => !(answers[q] ?? "").trim() || voice[q])

  const applyVoice = useCallback((fill: VoiceFill): number => {
    const { answers: now, voice: marks } = current.current
    const nextAnswers = { ...now }
    const nextMarks = { ...marks }
    let placed = 0
    for (const a of fill.answers) {
      if ((now[a.question] ?? "").trim() && !marks[a.question]) continue // typed while memoryd was matching: theirs wins
      nextMarks[a.question] = { quote: a.quote, before: marks[a.question]?.before ?? now[a.question] ?? "" }
      nextAnswers[a.question] = a.answer
      placed++
    }
    setAnswers(nextAnswers)
    setVoice(nextMarks)
    return placed
  }, [])

  const undoVoice = (qs: string[]) => {
    const next = { ...answers }
    const marks = { ...voice }
    for (const q of qs) {
      if (!marks[q]) continue
      next[q] = marks[q].before
      delete marks[q]
    }
    setAnswers(next)
    setVoice(marks)
  }

  const type = (q: string, value: string) => {
    setAnswers({ ...answers, [q]: value })
    if (voice[q]) {
      const marks = { ...voice }
      delete marks[q] // edited by hand: the owner's own answer now
      setVoice(marks)
    }
  }

  const submit = async () => {
    const r = await runAction(
      () => api.correctWorkflow(w.id, note.trim() || null, filled.map(([question, answer]) => ({ question, answer }))),
      "Saved. The workflow agents will use it next time they check this workflow.",
    )
    if (r) {
      setAnswers({})
      setVoice({})
      setVoiceRound((n) => n + 1)
      setNote("")
      onChanged()
    }
  }
  return (
    <section data-tour="workflow-questions" aria-labelledby="wf-tell" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>
        <span id="wf-tell">Tell the agents</span>
      </SectionLabel>
      {questions.length > 0 && (
        <ul className="mt-2 space-y-2">
          {questions.map((q, i) => (
            <li key={q} className="space-y-1">
              <p id={`wf-q-${i}`} className="flex items-start gap-1.5 text-[12.5px]">
                <MessageSquareText className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden /> {q}
              </p>
              <Textarea
                value={answers[q] ?? ""}
                onChange={(e) => type(q, e.target.value)}
                placeholder="Your answer"
                rows={1}
                aria-labelledby={`wf-q-${i}`}
                aria-describedby={voice[q] ? `wf-q-${i}-voice` : undefined}
                className="ml-5 min-h-8 w-[calc(100%-1.25rem)] py-1.5 text-[12.5px] md:text-[12.5px]"
              />
              {voice[q] && (
                <div id={`wf-q-${i}-voice`} className="ml-5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                  <span className="inline-flex items-center gap-1 rounded-full border border-ok-bd bg-ok-bg px-2 py-0.5 font-medium text-ok-fg">
                    <Mic className="size-3" aria-hidden /> Filled from voice
                  </span>
                  <span className="min-w-0 text-muted-foreground">
                    from your words: <q className="text-foreground">{voice[q].quote}</q>
                  </span>
                  <Button size="xs" variant="ghost" aria-label={`Undo the voice answer to: ${q}`} onClick={() => undoVoice([q])}>
                    <Undo2 aria-hidden /> Undo
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
      {questions.length > 0 && (
        <VoiceAnswers
          key={voiceRound}
          workflowId={w.id}
          askable={askable}
          apply={applyVoice}
          discard={() => undoVoice(Object.keys(voice))}
        />
      )}
      <Textarea
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={2}
        aria-label="What the map gets wrong or leaves out"
        placeholder="Anything the map gets wrong or leaves out, in your words."
        className="mt-2 text-[12.5px]"
      />
      <div className="mt-2 flex items-center gap-2">
        <Button size="sm" disabled={!online || (!note.trim() && !filled.length)} onClick={submit}>
          Save for the agents
        </Button>
        <span className="text-xs text-muted-foreground">Kept with this workflow; the agents must respect it and never overwrite it.</span>
      </div>
      {(base?.trim() || answered?.trim()) && (
        <div className="mt-3 rounded-lg border bg-background/60 px-3 py-2 text-xs whitespace-pre-wrap">
          <div className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">What you told them</div>
          {base?.trim()}
          {answered?.trim() && (
            <>
              {base?.trim() && "\n\n"}
              {answered.trim()}
            </>
          )}
        </div>
      )}
    </section>
  )
}
