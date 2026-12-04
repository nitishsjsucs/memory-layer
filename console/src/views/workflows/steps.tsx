import { useState } from "react"
import { ChevronDown, ChevronRight, Quote, TriangleAlert } from "lucide-react"
import type { CatalogWorkflow, Stage } from "@/lib/api"
import { fmtWhen } from "@/lib/format"
import { Pill, SectionLabel } from "@/components/bits"
import { KIND, plural } from "./labels"

export function StepsCard({ w }: { w: CatalogWorkflow }) {
  return (
    <section aria-labelledby="wf-steps" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-xs">{w.evidenceStatus === "supported-steps" ? "every step quotes your memory" : "some steps need confirming"}</span>}>
        <span id="wf-steps">Steps</span>
      </SectionLabel>
      <ol data-tour="workflow-steps" className="mt-3 space-y-0">
        {w.stages.map((s, i) => (
          <StageRow key={i} s={s} n={i + 1} last={i === w.stages.length - 1} />
        ))}
      </ol>
      <p className="mt-3 flex items-start gap-1.5 text-xs text-muted-foreground">
        <Quote className="mt-px size-3 shrink-0" aria-hidden />
        Text match, not execution verification: memoryd checked that each quote appears word for word in a moment it could read, at that
        second, in that app. It shows where the text was seen, not that the step worked.
      </p>
    </section>
  )
}

function StageRow({ s, n, last }: { s: Stage; n: number; last: boolean }) {
  const [open, setOpen] = useState(n === 1)
  const bodyId = `stage-${n}`
  return (
    <li className="relative grid grid-cols-[28px_1fr] gap-3 pb-4 last:pb-0">
      {!last && <span aria-hidden className="absolute top-7 bottom-0 left-[13px] w-px bg-border" />}
      <span aria-hidden className="z-10 flex size-7 items-center justify-center rounded-full border bg-background text-xs font-semibold tabular">
        {n}
      </span>
      <div className="min-w-0 pt-0.5">
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          aria-controls={bodyId}
          className="flex w-full flex-wrap items-center gap-x-2 gap-y-1 rounded-sm text-left"
        >
          {open ? <ChevronDown className="size-3.5 text-muted-foreground" aria-hidden /> : <ChevronRight className="size-3.5 text-muted-foreground" aria-hidden />}
          <span className="text-[13px] font-medium">
            <span className="sr-only">Step {n}: </span>
            {s.name}
          </span>
          {s.apps.map((a) => (
            <Pill key={a}>{a}</Pill>
          ))}
          <span className="text-xs text-muted-foreground tabular">seen on {plural(s.observedDays, "day")}</span>
        </button>
        <p className="mt-0.5 pl-5 text-[12.5px] text-muted-foreground">{s.description}</p>
        {open && (
          <ul id={bodyId} className="mt-2 space-y-2 pl-5">
            {s.procedure.map((p, i) => (
              <li key={i} className="text-[12.5px]">
                <div className="flex items-baseline gap-2">
                  <span className="w-[52px] shrink-0 text-xs font-semibold tracking-wide text-sky-700 uppercase dark:text-sky-300">{KIND[p.kind]}</span>
                  <span>{p.text}</span>
                </div>
                <blockquote className="mt-1 ml-[60px] rounded-md border-l-2 border-sky-500/40 bg-muted/50 px-2 py-1 text-xs leading-snug">
                  “{p.quote}”
                  <span className="ml-1.5 font-mono text-xs text-muted-foreground">
                    {p.app} · {fmtWhen(p.timestamp)}
                  </span>
                </blockquote>
              </li>
            ))}
            {s.openQuestions.map((q) => (
              <li key={q} className="flex items-start gap-1.5 text-xs text-warn-fg">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-label="Open question:" /> {q}
              </li>
            ))}
          </ul>
        )}
      </div>
    </li>
  )
}
