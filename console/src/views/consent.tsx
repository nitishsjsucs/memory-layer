import { memo } from "react"
import { History, Inbox } from "lucide-react"
import { api, type Consent } from "@/lib/api"
import { refreshAppData, useConnection, usePending } from "@/lib/app-data"
import { DURATION_LABEL, fmtIn, fmtWhen, purposeLabel } from "@/lib/format"
import { useAsync, useNow } from "@/lib/hooks"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { AgentAvatar, ConsentStatusBadge, EmptyState, PageHeader, SectionLabel } from "@/components/bits"
import { ConsentCard } from "@/components/consent-card"
import { EndAccessButton } from "@/components/end-access"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"

export function ConsentView() {
  const { online } = useConnection()
  const pending = usePending()
  // Decisions come from the console or the menu bar; approvals also run out by the clock, so check now and then too.
  const history = useAsync(() => api.consent("all").then((d) => d.consent.filter((c) => c.status !== "pending")), [], {
    enabled: online,
    intervalMs: 30_000,
    refreshOn: ["consent", "receipt"],
  })
  const waiting = pending.data ?? []
  const rows = history.data ?? []

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1100px] space-y-5">
        <PageHeader
          title="Consent"
          description="Agents without a standing grant can ask for a purpose your policy marks as requestable. You decide here or from the menu bar."
        />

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
              <EmptyState icon={Inbox} title="No agent is waiting for you">
                When an agent asks for access it doesn't have, the request shows up here and in the menu bar.
              </EmptyState>
            </div>
          ) : (
            <div data-tour="consent-cards" className="grid gap-3 md:grid-cols-2">
              {waiting.map((c) => (
                <ConsentCard key={c.id} consent={c} />
              ))}
            </div>
          )}
        </section>

        <section className="space-y-2" aria-labelledby="consent-history">
          <SectionLabel right={<StaleNote state={history} />}>
            <span id="consent-history">History</span>
          </SectionLabel>
          <div className="overflow-hidden rounded-xl border bg-card shadow-xs">
            {!history.data && history.error ? (
              <ErrorBlock title="Couldn't load history" error={history.error} onRetry={history.reload} />
            ) : !history.data ? (
              online ? <LoadingRows rows={3} label="Loading history" /> : <EmptyState icon={History} title="Waiting for memoryd" />
            ) : rows.length === 0 ? (
              <EmptyState icon={History} title="No decisions yet">
                Approved, denied and expired requests will be listed here.
              </EmptyState>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Requested</TableHead>
                    <TableHead>Agent</TableHead>
                    <TableHead>Purpose</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Decided</TableHead>
                    <TableHead>Duration</TableHead>
                    <TableHead>Expires</TableHead>
                    <TableHead className="text-right">Uses left</TableHead>
                    <TableHead className="w-24">
                      <span className="sr-only">Actions</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map((c) => (
                    <HistoryRow key={c.id} c={c} />
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}

const HistoryRow = memo(function HistoryRow({ c }: { c: Consent }) {
  const now = useNow(15_000)
  const live = c.status === "approved" && (!c.expires_at || new Date(c.expires_at).getTime() > now)
  return (
    <TableRow className="text-[12.5px]">
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(c.requested_at)}</TableCell>
      <TableCell>
        <span className="inline-flex items-center gap-2">
          <AgentAvatar name={c.agent_name} className="size-6 text-xs" />
          <span className="font-medium">{c.agent_name}</span>
        </span>
      </TableCell>
      <TableCell title={c.purpose_description}>{purposeLabel(c.purpose)}</TableCell>
      <TableCell>
        <ConsentStatusBadge status={c.status} />
      </TableCell>
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(c.decided_at)}</TableCell>
      <TableCell>{c.duration ? DURATION_LABEL[c.duration] : "—"}</TableCell>
      <TableCell className="whitespace-nowrap tabular">
        {c.expires_at ? (live ? fmtIn(c.expires_at, now) : fmtWhen(c.expires_at)) : "—"}
      </TableCell>
      <TableCell className="text-right tabular">{c.uses_left ?? "—"}</TableCell>
      <TableCell className="text-right">
        {live && <EndAccessButton consentId={c.id} agentName={c.agent_name} purpose={c.purpose} />}
      </TableCell>
    </TableRow>
  )
})
