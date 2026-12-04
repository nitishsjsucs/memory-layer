// Every consent request: the ones waiting for the owner, then the decided ones. Each agent's own page shows its share.
import { memo, useEffect, useRef } from "react"
import { History, Inbox } from "lucide-react"
import { api, type Consent } from "@/lib/api"
import { refreshAppData, useConnection, usePending } from "@/lib/app-data"
import { DURATION_LABEL, fmtIn, fmtWhen, purposeLabel } from "@/lib/format"
import { href, useAsync, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { AgentAvatar, ConsentStatusBadge, EmptyState, SectionLabel } from "@/components/bits"
import { ConsentCard } from "@/components/consent-card"
import { EndAccessButton } from "@/components/end-access"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"

/** Decided requests. Fetched again only when a request or a receipt changes (the status poll says so); "live" is by clock. */
export function useConsentHistory(enabled: boolean) {
  return useAsync(() => api.consent("all").then((d) => d.consent.filter((c) => c.status !== "pending")), [], {
    enabled,
    refreshOn: ["consent", "receipt"],
  })
}

/** Whether an approved request still gives access right now (its uses or its time may have run out). */
export function isLive(c: Consent, now: number): boolean {
  return c.status === "approved" && (!c.expires_at || new Date(c.expires_at).getTime() > now) && c.uses_left !== 0
}

export function RequestsView({ highlight }: { highlight: string | null }) {
  const { online } = useConnection()
  const pending = usePending()
  const history = useConsentHistory(online)
  const waiting = pending.data ?? []
  const rows = history.data ?? []

  return (
    <div className="space-y-5">
      <section className="space-y-2" aria-labelledby="consent-waiting">
        <SectionLabel right={waiting.length ? <span className="text-warn-fg">{waiting.length} waiting</span> : <StaleNote state={pending} />}>
          <span id="consent-waiting">Waiting for you</span>
        </SectionLabel>
        {!pending.data && pending.error ? (
          <div className="rounded-xl border bg-card">
            <ErrorBlock title="Couldn't load requests" error={pending.error} onRetry={refreshAppData} />
          </div>
        ) : !pending.data ? (
          <div className="rounded-xl border bg-card">
            {online ? <LoadingRows rows={2} label="Loading requests" /> : <EmptyState icon={Inbox} title="Waiting for memoryd" />}
          </div>
        ) : waiting.length === 0 ? (
          <div className="rounded-xl border border-dashed bg-card">
            <EmptyState
              icon={Inbox}
              title="No agent is waiting for you"
              action={
                <Button size="sm" variant="outline" asChild>
                  <a href={href("/agents")}>See your agents</a>
                </Button>
              }
            >
              When an agent asks for access it doesn't have, the request shows up here, on Home and in the menu bar.
            </EmptyState>
          </div>
        ) : (
          <div data-tour="consent-cards" className="grid grid-cols-1 gap-3 @2xl/main:grid-cols-2">
            {waiting.map((c) => (
              <ConsentCard key={c.id} consent={c} highlight={c.id === highlight} />
            ))}
          </div>
        )}
      </section>

      <section className="space-y-2" aria-labelledby="consent-history">
        <SectionLabel right={<StaleNote state={history} />}>
          <span id="consent-history">Decided</span>
        </SectionLabel>
        <div className="overflow-hidden rounded-xl border bg-card shadow-xs">
          {!history.data && history.error ? (
            <ErrorBlock title="Couldn't load past requests" error={history.error} onRetry={history.reload} />
          ) : !history.data ? (
            online ? <LoadingRows rows={3} label="Loading past requests" /> : <EmptyState icon={History} title="Waiting for memoryd" />
          ) : rows.length === 0 ? (
            <EmptyState icon={History} title="No decisions yet">
              Approved, denied and expired requests will be listed here.
            </EmptyState>
          ) : (
            <HistoryTable rows={rows} highlight={highlight} showAgent />
          )}
        </div>
      </section>
    </div>
  )
}

export function HistoryTable({ rows, highlight, showAgent }: { rows: Consent[]; highlight: string | null; showAgent?: boolean }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Asked</TableHead>
          {showAgent && <TableHead>Agent</TableHead>}
          <TableHead>Purpose</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Decided</TableHead>
          <TableHead>For</TableHead>
          <TableHead>Ends</TableHead>
          <TableHead className="text-right">Uses left</TableHead>
          <TableHead className="w-40">
            <span className="sr-only">Actions</span>
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((c) => (
          <HistoryRow key={c.id} c={c} highlight={c.id === highlight} showAgent={showAgent} />
        ))}
      </TableBody>
    </Table>
  )
}

const HistoryRow = memo(function HistoryRow({ c, highlight, showAgent }: { c: Consent; highlight: boolean; showAgent?: boolean }) {
  const now = useNow(15_000)
  const live = isLive(c, now)
  const ref = useRef<HTMLTableRowElement>(null)
  useEffect(() => {
    if (highlight) ref.current?.scrollIntoView({ block: "center" })
  }, [highlight])
  return (
    <TableRow ref={ref} className={cn("text-[12.5px]", highlight && "bg-sky-500/10")} aria-current={highlight ? "true" : undefined}>
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(c.requested_at)}</TableCell>
      {showAgent && (
        <TableCell>
          <a href={href("/agents", { agent: c.client_id })} className="item-link inline-flex items-center gap-2 font-medium">
            <AgentAvatar name={c.agent_name} className="size-6 text-xs" />
            {c.agent_name}
          </a>
        </TableCell>
      )}
      <TableCell title={c.purpose_description}>{purposeLabel(c.purpose)}</TableCell>
      <TableCell>
        <ConsentStatusBadge status={c.status} />
      </TableCell>
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(c.decided_at)}</TableCell>
      <TableCell>{c.duration ? DURATION_LABEL[c.duration] : "—"}</TableCell>
      <TableCell className="whitespace-nowrap tabular">{c.expires_at ? (live ? fmtIn(c.expires_at, now) : fmtWhen(c.expires_at)) : "—"}</TableCell>
      <TableCell className="text-right tabular">{c.uses_left ?? "—"}</TableCell>
      <TableCell className="text-right whitespace-nowrap">
        <a
          href={href("/receipts", { consent: c.id })}
          className="item-link px-1 text-xs text-muted-foreground"
          aria-label={`Receipts for ${c.agent_name}'s request for ${purposeLabel(c.purpose)}`}
        >
          Receipts
        </a>
        {live && <EndAccessButton consentId={c.id} agentName={c.agent_name} purpose={c.purpose} className="ml-1" />}
      </TableCell>
    </TableRow>
  )
})
