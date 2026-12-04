import type { ReactNode } from "react"
import type { Receipt } from "@/lib/api"
import { useAppData } from "@/lib/app-data"
import { fmtTime, fmtWhen, grantLabel, humanize, purposeLabel, reasonLabel } from "@/lib/format"
import { navigate } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { CopyButton, DecisionBadge, Field, ReasonChip, SectionLabel } from "./bits"

function Section({ title, children, right }: { title: string; children: ReactNode; right?: ReactNode }) {
  return (
    <section className="space-y-1.5 border-t px-5 py-3.5">
      <SectionLabel right={right}>{title}</SectionLabel>
      {children}
    </section>
  )
}

function BudgetBar({ label, value }: { label: string; value: string }) {
  const [used, max] = value.split("/").map((x) => Number(x))
  const pct = max > 0 ? Math.min(100, (used / max) * 100) : 0
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span className="font-mono tabular">{value}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-foreground/70" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}

function HashRow({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="flex items-center gap-2 py-0.5">
      <span className="w-28 shrink-0 text-xs text-muted-foreground">{label}</span>
      <code className="min-w-0 flex-1 truncate font-mono text-[11px]" title={value ?? ""}>
        {value ?? "—"}
      </code>
      {value && <CopyButton text={value} label="Copy" className="h-5 px-1.5 text-[10px]" />}
    </div>
  )
}

/** Every field of a receipt, grouped. */
export function ReceiptSheet({ receipt, onOpenChange }: { receipt: Receipt | null; onOpenChange: (open: boolean) => void }) {
  const { agentName } = useAppData()
  const r = receipt
  return (
    <Sheet open={!!r} onOpenChange={onOpenChange}>
      <SheetContent className="w-[460px] gap-0 overflow-y-auto p-0 sm:max-w-[460px]" onOpenAutoFocus={(e) => e.preventDefault()}>
        {r && (
          <>
            <SheetHeader className="px-5 pt-5 pb-3.5">
              <div className="flex items-center gap-2">
                <SheetTitle className="text-base">Receipt #{r.seq}</SheetTitle>
                <DecisionBadge decision={r.decision} />
              </div>
              <SheetDescription>
                {agentName(r.client_id)} · {r.tool} · {fmtWhen(r.ts)}
              </SheetDescription>
            </SheetHeader>

            <Section title="Request">
              <dl>
                <Field label="Agent">
                  {agentName(r.client_id)} <span className="font-mono text-xs text-muted-foreground">({r.client_id})</span>
                </Field>
                <Field label="Tool" mono>
                  {r.tool}
                </Field>
                <Field label="Purpose">{purposeLabel(r.purpose)}</Field>
                <Field label="Time">{new Date(r.ts).toLocaleString(undefined, { hour12: false })}</Field>
                <Field label="Decision">
                  <span className="inline-flex items-center gap-2">
                    <DecisionBadge decision={r.decision} />
                    <span className="text-xs text-muted-foreground">{humanize(r.reason)}</span>
                  </span>
                </Field>
                <Field label="Grant">
                  {r.grant?.startsWith("consent:") ? (
                    <button className="underline underline-offset-2" onClick={() => navigate("/consent")}>
                      {grantLabel(r.grant)}
                    </button>
                  ) : (
                    grantLabel(r.grant)
                  )}
                </Field>
                {r.consent_id && (
                  <Field label="Consent request" mono>
                    <button className="underline underline-offset-2" onClick={() => navigate("/consent")}>
                      {r.consent_id}
                    </button>
                  </Field>
                )}
                <Field label="Retrieval" mono>
                  {r.retrieval ?? "—"}
                </Field>
                {r.derived_from && (
                  <Field label="Derived from">
                    {derivedText(r.derived_from)}
                  </Field>
                )}
                <Field label="Latency" mono>
                  {r.latency_ms} ms
                </Field>
                <Field label="Search window">
                  {r.scope?.from || r.scope?.to ? `${fmtWhen(r.scope?.from)} → ${fmtWhen(r.scope?.to)}` : "—"}
                </Field>
              </dl>
            </Section>

            <Section title={`Released · ${r.released.length}`}>
              {r.released.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {r.tool === "my_access" ? "my_access never releases memory." : "Nothing left memoryd."}
                </p>
              ) : (
                <ul className="divide-y rounded-md border">
                  {r.released.map((x) => (
                    <li key={x.ref} className="flex items-center gap-3 px-2.5 py-1.5 text-xs">
                      <code className="font-mono">{x.ref}</code>
                      <span className="font-mono text-muted-foreground tabular">{fmtTime(x.ts, true)}</span>
                      <span className="ml-auto text-muted-foreground tabular">{x.chars} chars</span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-[11px] text-muted-foreground">References only. Receipts never store the query or the released text.</p>
            </Section>

            <Section title="Masked">
              {Object.keys(r.masked).length === 0 ? (
                <p className="text-xs text-muted-foreground">Nothing was masked.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(r.masked).map(([k, n]) => (
                    <span key={k} className="inline-flex h-5 items-center gap-1 rounded border bg-muted px-1.5 font-mono text-[11px]">
                      [{k}] <b className="tabular">×{n}</b>
                    </span>
                  ))}
                </div>
              )}
            </Section>

            <Section title={`Withheld · ${r.withheld.count}`}>
              {r.withheld.count === 0 ? (
                <p className="text-xs text-muted-foreground">Nothing was withheld.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(r.withheld.by_reason).map(([k, n]) => (
                    <ReasonChip key={k} reason={k} count={n} />
                  ))}
                </div>
              )}
              {r.withheld.count > 0 && (
                <p className="text-[11px] text-muted-foreground">
                  The agent was told only that more matched outside its access, never how many or where.
                </p>
              )}
            </Section>

            <Section title="Budget">
              {r.budget ? (
                <div className="space-y-2">
                  <BudgetBar label="Snippets" value={r.budget.items} />
                  <BudgetBar label="Characters" value={r.budget.chars} />
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">No budget applies to this receipt.</p>
              )}
            </Section>

            <Section title="Integrity">
              <HashRow label="Query SHA-256" value={r.query_sha256 ?? null} />
              <HashRow label="Policy" value={r.policy_version != null ? `v${r.policy_version} · ${r.policy_sha256 ?? "—"}` : null} />
              <HashRow label="Previous hash" value={r.prev_hash} />
              <HashRow label="Record hash" value={r.record_hash} />
            </Section>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

/** One-line receipt for the popover and the agents page. */
export function CompactReceipt({ r, onClick, className }: { r: Receipt; onClick?: () => void; className?: string }) {
  const { agentName } = useAppData()
  const detail =
    r.decision === "allow"
      ? r.tool === "my_access"
        ? "checked its access"
        : `${r.released.length} released${r.withheld.count ? ` · ${r.withheld.count} withheld` : ""}`
      : r.decision === "pending"
        ? "asked for consent"
        : reasonLabel(r.reason)
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn("flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs hover:bg-accent", className)}
    >
      <span className="w-10 shrink-0 font-mono text-[11px] text-muted-foreground tabular">{fmtTime(r.ts)}</span>
      <span className="min-w-0 flex-1 truncate">
        <b className="font-medium">{agentName(r.client_id)}</b>
        <span className="text-muted-foreground">
          {" "}
          · {r.purpose ? purposeLabel(r.purpose) : r.tool} · {detail}
        </span>
      </span>
      <DecisionBadge decision={r.decision} />
    </button>
  )
}

/** What a workflow tool's answer was computed from, in words. */
function derivedText(d: NonNullable<Receipt["derived_from"]>): string {
  const parts: string[] = []
  if (d.verified_references != null) parts.push(`${d.verified_references} source references verified on save`)
  if (d.workflows != null) parts.push(`${d.released ?? 0} of ${d.workflows} workflows released`)
  if (d.workflow) parts.push(`workflow ${d.workflow.slice(0, 11)}`)
  if (d.workflow_id) parts.push(`saved as ${d.workflow_id.slice(0, 11)}`)
  if (d.moments != null) parts.push(`${d.moments} moments in scope`)
  if (d.day) parts.push(`day ${d.day}`)
  if (d.catalog_revision != null) parts.push(`catalog revision ${d.catalog_revision}`)
  return parts.join(" · ") || "—"
}
