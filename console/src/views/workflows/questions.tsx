import { useState } from "react"
import { MessageSquareText } from "lucide-react"
import { api, type CatalogWorkflow } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { SectionLabel } from "@/components/bits"

/** memoryd appends the owner's answers to their correction under this line. */
const ANSWERS_HEADER = "Workflow answers (user supplied):"

export function Questions({ w, onChanged }: { w: CatalogWorkflow; onChanged: () => void }) {
  const { online } = useConnection()
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [note, setNote] = useState("")
  const [base, answered] = (w.userCorrection ?? "").split(ANSWERS_HEADER)
  const questions = w.openQuestions
  const filled = Object.entries(answers).filter(([, a]) => a.trim())
  const submit = async () => {
    const r = await runAction(
      () => api.correctWorkflow(w.id, note.trim() || null, filled.map(([question, answer]) => ({ question, answer }))),
      "Saved. The workflow agents will use it next time they check this workflow.",
    )
    if (r) {
      setAnswers({})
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
              <Input
                value={answers[q] ?? ""}
                onChange={(e) => setAnswers({ ...answers, [q]: e.target.value })}
                placeholder="Your answer"
                aria-labelledby={`wf-q-${i}`}
                className="ml-5 h-8 w-[calc(100%-1.25rem)] text-[12.5px]"
              />
            </li>
          ))}
        </ul>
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
