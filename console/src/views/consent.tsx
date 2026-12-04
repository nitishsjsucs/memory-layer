import { History, Inbox, Loader2 } from "lucide-react"
import { api, type Consent } from "@/lib/api"
import { useAction, useAppData } from "@/lib/app-data"
import { DURATION_LABEL, fmtIn, fmtWhen, purposeLabel } from "@/lib/format"
import { useAsync, useNow } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog"
import { AgentAvatar, ConsentStatusBadge, EmptyState, PageHeader, SectionLabel } from "@/components/bits"
import { ConsentCard } from "@/components/consent-card"

export function ConsentView() {
  const { status, error, pending } = useAppData()
  const online = !!status && !error
  const history = useAsync(() => api.consent("all"), [status?.consent_pending, status?.receipts], {
    enabled: online,
    intervalMs: 15_000,
  })
  const rows = (history.data?.consent ?? []).filter((c) => c.status !== "pending")

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1100px] space-y-5">
        <PageHeader
          title="Consent"
          description="Agents without a standing grant can ask for a purpose your policy marks as requestable. You decide here or from the menu bar."
        />

        <section className="space-y-2">
          <SectionLabel right={pending.length ? <span className="text-warn-fg">{pending.length} waiting</span> : null}>Waiting for you</SectionLabel>
          {pending.length === 0 ? (
            <div className="rounded-xl border border-dashed bg-card">
              <EmptyState icon={Inbox} title={online ? "No agent is waiting for you" : "Waiting for memoryd"}>
                When an agent asks for access it doesn't have, the request shows up here and in the menu bar.
              </EmptyState>
            </div>
          ) : (
            <div data-tour="consent-cards" className="grid gap-3 md:grid-cols-2">
              {pending.map((c) => (
                <ConsentCard key={c.id} consent={c} />
              ))}
            </div>
          )}
        </section>

        <section className="space-y-2">
          <SectionLabel right={history.loading ? <Loader2 className="size-3 animate-spin" /> : null}>History</SectionLabel>
          <div className="overflow-hidden rounded-xl border bg-card shadow-xs">
            {rows.length === 0 ? (
              <EmptyState icon={History} title={history.error ? "Couldn't load history" : "No decisions yet"}>
                {history.error?.message ?? "Approved, denied and expired requests will be listed here."}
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
                    <TableHead className="w-24" />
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

function HistoryRow({ c }: { c: Consent }) {
  const act = useAction()
  const now = useNow(15_000)
  const live = c.status === "approved" && (!c.expires_at || new Date(c.expires_at).getTime() > now)
  return (
    <TableRow className="text-[12.5px]">
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(c.requested_at)}</TableCell>
      <TableCell>
        <span className="inline-flex items-center gap-2">
          <AgentAvatar name={c.agent_name} className="size-5 text-[8.5px]" />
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
        {live && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button size="xs" variant="outline">
                End now
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>End {c.agent_name}'s access for {purposeLabel(c.purpose)}?</AlertDialogTitle>
                <AlertDialogDescription>
                  The temporary grant stops immediately. {c.agent_name} will have to ask again.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Keep it</AlertDialogCancel>
                <AlertDialogAction onClick={() => act(() => api.revokeConsent(c.id), `${c.agent_name}: temporary access ended`)}>
                  End access
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        )}
      </TableCell>
    </TableRow>
  )
}

