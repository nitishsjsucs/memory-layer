import type { CatalogWorkflow, Timing } from "@/lib/api"
import { fmtTime, fmtWhen } from "@/lib/format"
import { Pill, SectionLabel } from "@/components/bits"
import { minutes, plural } from "./labels"

export function TimingCard({ timing: t }: { timing: Timing }) {
  return (
    <section data-tour="workflow-timing" aria-labelledby="wf-timing" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel right={<span className="text-xs">estimated elapsed time, including pauses</span>}>
        <span id="wf-timing">Time per run</span>
      </SectionLabel>
      <p className="mt-2 text-[13px]">
        <b className="font-semibold">{minutes(t.averageMinutes)}</b>
        <span className="text-muted-foreground">
          {" "}
          on average across {plural(t.sampleCount, "timed run")}
          {t.sampleCount > 1 && ` (${t.minMinutes}–${t.maxMinutes} min)`}. memoryd computed this from the verified start and end of each run;
          no model estimated it.
        </span>
      </p>
      <ul className="mt-2 divide-y">
        {t.runs.map((r) => (
          <li key={r.start.ref} className="grid grid-cols-[150px_1fr] gap-3 py-1.5 text-xs">
            <span className="tabular">
              {fmtWhen(r.start.timestamp)} → {fmtTime(r.end.timestamp)}
            </span>
            <span className="min-w-0 text-muted-foreground">{r.summary}</span>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function Insights({ w }: { w: CatalogWorkflow }) {
  const lists: [string, string[]][] = [
    ["Variations", w.variations],
    ["Handoffs", w.handoffs],
    ["Limitations", w.limitations],
  ]
  if (!w.bottlenecks.length && lists.every(([, l]) => !l.length)) return null
  return (
    <section data-tour="workflow-variations" aria-label="Where it slows down, variations and limits" className="grid grid-cols-1 gap-4 rounded-xl border bg-card p-4 shadow-xs @xl/main:grid-cols-2">
      {w.bottlenecks.length > 0 && (
        <div className="@xl/main:col-span-2">
          <SectionLabel>Where it slows down</SectionLabel>
          <ul className="mt-2 space-y-1.5">
            {w.bottlenecks.map((b) => (
              <li key={b.label} className="rounded-lg border border-warn-bd bg-warn-bg/40 px-3 py-2 text-[12.5px]">
                <div className="flex flex-wrap items-center gap-2">
                  <b className="font-medium">{b.label}</b>
                  <Pill tone="warn">{b.type}</Pill>
                  <span className="text-xs text-muted-foreground">
                    in “{b.stage}” · {b.control === "direct" ? "yours to change" : b.control}
                  </span>
                </div>
                <p className="mt-0.5 text-muted-foreground">{b.detail}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
      {lists.map(([title, items]) =>
        items.length ? (
          <div key={title}>
            <SectionLabel>{title}</SectionLabel>
            <ul className="mt-2 list-disc space-y-1 pl-4 text-[12.5px] text-muted-foreground marker:text-border">
              {items.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </div>
        ) : null,
      )}
    </section>
  )
}
