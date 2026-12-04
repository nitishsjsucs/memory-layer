import { useState, type ReactNode } from "react"
import { ChevronDown, ChevronRight, Quote, TriangleAlert } from "lucide-react"
import type { CatalogWorkflow, ProcedureItem, Sharing, Stage } from "@/lib/api"
import { dayKey, fmtWhen } from "@/lib/format"
import { href } from "@/lib/hooks"
import { Pill, SectionLabel } from "@/components/bits"
import { StepFrames } from "@/components/frames/step-frames"
import { KIND, plural } from "./labels"
import { staleProse } from "./markers"
import { StaleTag } from "./stale-tag"
import { VariableText } from "./variables"

/** Why a step is not shared on its own, when the workflow otherwise is: its evidence is gone. */
function stepNote(s: Stage): string | null {
  if (s.evidenceDeleted) return "Not shared: every moment this step cited was deleted by Forget or an exclusion."
  if (s.evidenceExpired) return "Not shared: every moment this step cited expired under your retention setting."
  return null
}

export function StepsCard({ w, sharing }: { w: CatalogWorkflow; sharing?: Sharing | null }) {
  const why = w.textRemoved?.reason === "excluded" ? "an app or site you excluded" : "a time you forgot"
  const stale = staleProse(w)
  return (
    <section aria-labelledby="wf-steps" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-xs">{w.evidenceStatus === "supported-steps" ? "every step quotes your memory" : "some steps need confirming"}</span>}>
        <span id="wf-steps">Steps</span>
      </SectionLabel>
      <ol data-tour="workflow-steps" className="mt-3 space-y-0">
        {w.stages.map((s, i) => (
          <StageRow
            key={i}
            s={s}
            n={i + 1}
            last={i === w.stages.length - 1}
            shared={sharing?.steps?.[i]}
            renamed={w.textRemoved?.renamed.includes(`stages[${i}].name`) ? why : null}
            stale={stale && s.userEdited !== true ? stale : null}
            frames={<StepFrames w={w} stage={s} index={i} />}
          />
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

function StageRow({
  s,
  n,
  last,
  shared,
  renamed,
  stale,
  frames,
}: {
  s: Stage
  n: number
  last: boolean
  /** Whether this step could be released at all (from memoryd's sharing.steps); undefined when not known. */
  shared?: boolean
  /** Its name was replaced with "Step N" because the name repeated a detail found only in this. */
  renamed: string | null
  /** Why its description may be out of date (the agents have not rewritten it yet), or null. */
  stale: string | null
  /** The screenshots behind this step's evidence (owner only), shown while the step is open. */
  frames?: ReactNode
}) {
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
            <VariableText text={s.name} field={`stages[${n - 1}].name`} />
          </span>
          {s.apps.map((a) => (
            <Pill key={a}>{a}</Pill>
          ))}
          <span className="text-xs text-muted-foreground tabular">seen on {plural(s.observedDays, "day")}</span>
          {s.evidenceDeleted && <Pill tone="bad">Evidence deleted</Pill>}
          {!s.evidenceDeleted && s.evidenceExpired && <Pill tone="warn">Evidence expired</Pill>}
          {shared === false && !s.evidenceDeleted && !s.evidenceExpired && <Pill>Not shared</Pill>}
        </button>
        <p className="mt-0.5 pl-5 text-[12.5px] text-muted-foreground">
          <VariableText text={s.description} field={`stages[${n - 1}].description`} />
          {stale && s.description && <StaleTag why={stale} />}
        </p>
        {stepNote(s) && <p className="mt-0.5 pl-5 text-xs text-warn-fg">{stepNote(s)}</p>}
        {renamed && (
          <p className="mt-0.5 pl-5 text-xs text-muted-foreground">
            Named “Step {n}” by memoryd: its earlier name repeated a detail found only in {renamed}, so it was removed.
          </p>
        )}
        {open && (
          <ul id={bodyId} className="mt-2 space-y-2 pl-5">
            {s.procedure.map((p, i) => (
              <li key={i} className="text-[12.5px]">
                <div className="flex items-baseline gap-2">
                  <span className="w-[52px] shrink-0 text-xs font-semibold tracking-wide text-sky-700 uppercase dark:text-sky-300">{KIND[p.kind]}</span>
                  <VariableText text={p.text} field={`stages[${n - 1}].procedure[${i}]`} />
                </div>
                <Source p={p} />
              </li>
            ))}
            {s.openQuestions.map((q) => (
              <li key={q} className="flex items-start gap-1.5 text-xs text-warn-fg">
                <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-label="Open question:" /> {q}
              </li>
            ))}
          </ul>
        )}
        {open && frames}
      </div>
    </li>
  )
}

/** The quote a step was verified against, with where it was seen. No quote, no quotation marks: say why instead. */
function Source({ p }: { p: ProcedureItem }) {
  const where = (
    <a
      href={href("/memory", { day: dayKey(new Date(p.timestamp)), m: p.ref })}
      className="item-link ml-1.5 font-mono text-xs text-muted-foreground"
      aria-label={`Open the moment from ${p.app}, ${fmtWhen(p.timestamp)}, in Memory`}
    >
      {p.app} · {fmtWhen(p.timestamp)}
    </a>
  )
  if (p.quote)
    return (
      <blockquote className="mt-1 ml-[60px] rounded-md border-l-2 border-sky-500/40 bg-muted/50 px-2 py-1 text-xs leading-snug">
        “{p.quote}”{where}
      </blockquote>
    )
  return (
    <p className="mt-1 ml-[60px] rounded-md border-l-2 border-dashed border-border px-2 py-1 text-xs leading-snug text-muted-foreground">
      {p.expired
        ? "Quote gone: the moment expired under your retention setting. The step stays as written."
        : p.sourceUnavailable
          ? "Quote not shown: memory no longer holds the moment it came from."
          : "No quote for this item."}
      <span className="ml-1.5 font-mono">
        {p.app} · {fmtWhen(p.timestamp)}
      </span>
    </p>
  )
}
