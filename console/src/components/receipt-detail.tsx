import { useCallback, type ReactNode } from "react"
import { ArrowUpRight, Users } from "lucide-react"
import type { ClientKind, Receipt } from "@/lib/api"
import { useAgentName, useClientKind } from "@/lib/app-data"
import { dayKey, fmtTime, fmtWhen, fmtWhenDay, grantLabel, humanize, purposeLabel, reasonLabel, toolLabel } from "@/lib/format"
import { href } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { CopyButton, DecisionBadge, Field, ReasonChip, SectionLabel } from "./bits"

function Section({ title, children, right, tour }: { title: string; children: ReactNode; right?: ReactNode; tour?: string }) {
  return (
    <section data-tour={tour} className="space-y-1.5 border-t px-5 py-3.5">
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
      <code className="min-w-0 flex-1 truncate font-mono text-xs" title={value ?? ""}>
        {value ?? "—"}
      </code>
      {value && <CopyButton text={value} label="Copy" ariaLabel={`Copy ${label}`} />}
    </div>
  )
}

/** Who a receipt is from, in words: "You" for the owner's own actions, otherwise the agent's name. */
export function useWho(): (clientId: string) => { name: string; kind: ClientKind } {
  const agentName = useAgentName()
  const kindOf = useClientKind()
  return useCallback(
    (id: string) => {
      const kind = kindOf(id)
      return { kind, name: kind === "owner" ? "You" : agentName(id) }
    },
    [agentName, kindOf],
  )
}

/**
 * A released moment, opened in Memory: on its day, selected, and seen through the same agent and purpose as the request
 * (a See-as view, which writes no receipt). The owner's own receipts open it without a lens.
 */
export function momentHref(r: Pick<Receipt, "client_id" | "purpose">, item: { ref: string; ts: string | null }, kind: ClientKind): string {
  const lens = kind !== "owner" && r.purpose ? { agent: r.client_id, purpose: r.purpose } : {}
  return href("/memory", { day: item.ts ? dayKey(new Date(item.ts)) : null, m: item.ref, ...lens })
}

/**
 * A teammate's shared item a Memory Layer agent read (`team:<item id>@v<version>`), not a captured moment: it opens in
 * Team's library. null for every other reference.
 */
export function teamRef(ref: string): { id: string; version: number | null } | null {
  const m = /^team:([^@\s]+)(?:@v(\d+))?$/.exec(ref)
  return m ? { id: m[1], version: m[2] ? Number(m[2]) : null } : null
}

/** Where a consent request is shown: on its agent's page for an outside agent, otherwise in the list of all requests. */
export function consentHref(clientId: string, consentId: string, kind: ClientKind): string {
  return kind === "agent" ? href("/agents", { agent: clientId, request: consentId }) : href("/agents", { view: "requests", request: consentId })
}

/** The owner's own actions, in words. Only what the receipt itself records. */
function OwnerSummary({ r }: { r: Receipt }) {
  if (r.tool === "forget" && r.range) {
    const idx = r.deleted?.index
    const wf = idx?.workflow_citations?.workflows
    return (
      <p className="text-[13px] leading-snug">
        You forgot everything from {fmtWhenDay(r.range.from)} to {fmtWhenDay(r.range.to)}.{" "}
        {idx?.moments != null && <>memoryd deleted {idx.moments} {idx.moments === 1 ? "moment" : "moments"} from its index</>}
        {wf ? <> and changed {wf} {wf === 1 ? "workflow" : "workflows"} that cited that time</> : null}
        {idx?.moments != null && "."}
        {r.deleted?.capture_error && <> The capture service could not be reached: {r.deleted.capture_error}</>}
      </p>
    )
  }
  if (r.tool === "draft_workflow") {
    const wid = r.workflow_id ?? r.derived_from?.workflow_id
    const what = r.kind === "sop" ? "a step-by-step guide" : "a skill"
    return (
      <p className="text-[13px] leading-snug">
        You drafted {what} from{" "}
        {wid ? (
          <a className="item-link underline" href={href("/workflows", { wf: wid })}>
            this workflow
          </a>
        ) : (
          "a workflow"
        )}
        .{" "}
        {r.sent_to_model
          ? `Its text and the quotes from the ${r.released.length} ${r.released.length === 1 ? "moment" : "moments"} listed below were sent to ${r.model ?? "the model"}.`
          : (r.note ?? "Nothing was sent to a model.")}
      </p>
    )
  }
  return null
}

/** Every field of a receipt, grouped. */
export function ReceiptSheet({ receipt, onOpenChange }: { receipt: Receipt | null; onOpenChange: (open: boolean) => void }) {
  const whoOf = useWho()
  const r = receipt
  const who = r ? whoOf(r.client_id) : null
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
                {who!.name} · {toolLabel(r.tool)} · {fmtWhen(r.ts)}
              </SheetDescription>
            </SheetHeader>

            {who!.kind === "owner" && (
              <Section title="What happened">
                <OwnerSummary r={r} />
              </Section>
            )}

            <Section title="Request">
              <dl>
                <Field label={who!.kind === "owner" ? "Who" : "Agent"}>
                  {who!.kind === "agent" ? (
                    <a className="item-link underline" href={href("/agents", { agent: r.client_id })}>
                      {who!.name}
                    </a>
                  ) : (
                    who!.name
                  )}{" "}
                  <span className="font-mono text-xs text-muted-foreground">({r.client_id})</span>
                  {who!.kind === "memory_layer" && <span className="block text-xs text-muted-foreground">One of Memory Layer's own agents.</span>}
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
                    <a className="item-link underline" href={consentHref(r.client_id, r.grant.slice(8), who!.kind)}>
                      {grantLabel(r.grant)}
                    </a>
                  ) : (
                    grantLabel(r.grant)
                  )}
                </Field>
                {r.consent_id && (
                  <Field label="Consent request" mono>
                    <a className="item-link underline" href={consentHref(r.client_id, r.consent_id, who!.kind)}>
                      {r.consent_id}
                    </a>
                  </Field>
                )}
                <Field label="Retrieval" mono>
                  {r.retrieval ?? "—"}
                </Field>
                {r.derived_from && (
                  <Field label="Derived from">
                    {derivedText(r.derived_from)}
                    {(r.derived_from.workflow ?? r.derived_from.workflow_id) && (
                      <a
                        className="item-link ml-1 underline"
                        href={href("/workflows", { wf: r.derived_from.workflow ?? r.derived_from.workflow_id })}
                      >
                        Open the workflow
                      </a>
                    )}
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

            <Section title={`Released · ${r.released.length}`} tour="receipt-released">
              {r.released.length === 0 ? (
                <p className="text-xs text-muted-foreground">
                  {r.tool === "my_access" ? "my_access never releases memory." : "Nothing left memoryd."}
                </p>
              ) : (
                <ul className="divide-y rounded-md border">
                  {r.released.map((x) => {
                    const team = teamRef(x.ref)
                    if (team)
                      return (
                        <li key={x.ref}>
                          <a
                            href={href("/team", { item: team.id })}
                            className="flex items-center gap-3 px-2.5 py-1.5 text-xs hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
                            aria-label={`Open the teammate's shared item ${team.id} in Team. Not one of your moments.`}
                          >
                            <Users className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />
                            <span>
                              Teammate's item{team.version != null ? `, version ${team.version}` : ""}
                              <span className="text-muted-foreground"> · not a moment</span>
                            </span>
                            <span className="ml-auto text-muted-foreground tabular">{x.chars} chars</span>
                            <ArrowUpRight className="size-3.5 text-muted-foreground" aria-hidden />
                          </a>
                        </li>
                      )
                    return (
                    <li key={x.ref}>
                      <a
                        href={momentHref(r, x, who!.kind)}
                        className="flex items-center gap-3 px-2.5 py-1.5 text-xs hover:bg-accent focus-visible:bg-accent focus-visible:outline-none"
                        aria-label={`Open ${x.ref} in Memory${who!.kind !== "owner" && r.purpose ? `, as ${who!.name} sees it` : ""}`}
                      >
                        <code className="font-mono">{x.ref}</code>
                        <span className="font-mono text-muted-foreground tabular">{x.ts ? fmtTime(x.ts, true) : "—"}</span>
                        <span className="ml-auto text-muted-foreground tabular">{x.chars} chars</span>
                        <ArrowUpRight className="size-3.5 text-muted-foreground" aria-hidden />
                      </a>
                    </li>
                    )
                  })}
                </ul>
              )}
              <p className="text-xs text-muted-foreground">
                References only. Receipts never store the query or the released text.
                {r.released.some((x) => !teamRef(x.ref)) &&
                  (who!.kind !== "owner" && r.purpose
                    ? ` A moment opens in Memory, seen through ${who!.name}'s access for ${purposeLabel(r.purpose)} as it is now.`
                    : " A moment opens in Memory.")}
                {r.released.some((x) => teamRef(x.ref)) &&
                  " A teammate's item is what a teammate shared with you, not something captured on this Mac; it opens in Team's library."}
              </p>
            </Section>

            <Section title="Masked">
              {Object.keys(r.masked).length === 0 ? (
                <p className="text-xs text-muted-foreground">Nothing was masked.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(r.masked).map(([k, n]) => (
                    <span key={k} className="inline-flex h-5 items-center gap-1 rounded border bg-muted px-1.5 font-mono text-xs">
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
                <p className="text-xs text-muted-foreground">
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
  const whoOf = useWho()
  const who = whoOf(r.client_id)
  const detail =
    r.tool === "forget"
      ? "forgot a time range"
      : r.tool === "draft_workflow"
        ? `drafted a ${r.kind === "sop" ? "guide" : "skill"}`
        : r.decision === "allow"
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
      <span className="w-11 shrink-0 font-mono text-xs text-muted-foreground tabular">{fmtTime(r.ts)}</span>
      <span className="min-w-0 flex-1 truncate">
        <b className="font-medium">{who.name}</b>
        <span className="text-muted-foreground">
          {" "}
          · {r.purpose ? purposeLabel(r.purpose) : toolLabel(r.tool)} · {detail}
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
