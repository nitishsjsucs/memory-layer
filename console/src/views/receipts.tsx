import { memo, useMemo, useState } from "react"
import { CircleCheck, Loader2, ReceiptText, ShieldCheck, TriangleAlert, X } from "lucide-react"
import { api, type Decision, type Receipt, type VerifyResult } from "@/lib/api"
import { useAgentName, useAgents, useAppState, useConnection } from "@/lib/app-data"
import { DECISION_LABEL, fmtWhen, purposeLabel, reasonLabel } from "@/lib/format"
import { navigate, useAsync, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { DecisionBadge, EmptyState, PageHeader } from "@/components/bits"
import { ReceiptSheet } from "@/components/receipt-detail"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"

const DECISIONS: Decision[] = ["allow", "deny", "pending", "error"]

export function ReceiptsView() {
  const route = useRoute()
  const { online } = useConnection()
  const agents = useAgents().data
  const agentName = useAgentName()
  const inLog = useAppState((s) => s.status?.receipts)
  const agent = route.query.get("agent") ?? "all"
  const decision = (route.query.get("decision") ?? "all") as Decision | "all"
  const setFilter = (k: "agent" | "decision", v: string) => {
    const next = { agent: agent === "all" ? null : agent, decision: decision === "all" ? null : decision, [k]: v === "all" ? null : v }
    navigate("/receipts", next)
  }

  const list = useAsync(
    () =>
      api
        .receipts({ limit: 500, agent: agent === "all" ? undefined : agent, decision: decision === "all" ? undefined : decision })
        .then((d) => d.receipts),
    [agent, decision],
    { enabled: online, refreshOn: ["receipt"] },
  )
  const [open, setOpen] = useState<Receipt | null>(null)
  const [verifying, setVerifying] = useState(false)
  const [verify, setVerify] = useState<VerifyResult | { error: string } | null>(null)

  const agentIds = useMemo(() => {
    const ids = new Set((agents ?? []).map((a) => a.id))
    for (const r of list.data ?? []) ids.add(r.client_id)
    if (agent !== "all") ids.add(agent)
    return [...ids].sort()
  }, [agents, list.data, agent])

  const runVerify = async () => {
    setVerifying(true)
    try {
      setVerify(await api.verifyReceipts())
    } catch (e) {
      setVerify({ error: e instanceof Error ? e.message : String(e) })
    } finally {
      setVerifying(false)
    }
  }

  const receipts = list.data ?? []
  const filtered = agent !== "all" || decision !== "all"

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden px-6 pt-4 pb-5">
      <PageHeader
        title="Receipts"
        description="One hash-chained record per agent request, written before the answer leaves. Never the query or the text."
        actions={
          <span data-tour="verify">
            <Button variant="outline" size="sm" onClick={runVerify} disabled={verifying || !online}>
              {verifying ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
              Verify chain
            </Button>
          </span>
        }
      />

      {verify && <VerifyBanner v={verify} onClose={() => setVerify(null)} />}

      <div className="flex shrink-0 flex-wrap items-center gap-2">
        <Select value={agent} onValueChange={(v) => setFilter("agent", v)}>
          <SelectTrigger size="sm" className="w-[180px]" aria-label="Agent">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All agents</SelectItem>
            {agentIds.map((id) => (
              <SelectItem key={id} value={id}>
                {agentName(id)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={decision} onValueChange={(v) => setFilter("decision", v)}>
          <SelectTrigger size="sm" className="w-[150px]" aria-label="Decision">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All decisions</SelectItem>
            {DECISIONS.map((d) => (
              <SelectItem key={d} value={d}>
                {DECISION_LABEL[d]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {filtered && (
          <Button variant="ghost" size="sm" onClick={() => navigate("/receipts")}>
            <X /> Clear
          </Button>
        )}
        <span className="ml-auto flex items-center gap-3 text-xs text-muted-foreground tabular">
          <StaleNote state={list} />
          {list.data && (
            <span>
              {receipts.length} shown{inLog != null ? ` · ${inLog} in the log` : ""}
            </span>
          )}
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-auto rounded-xl border bg-card shadow-xs">
        {list.error && !list.data ? (
          <ErrorBlock title="Couldn't load receipts" error={list.error} onRetry={list.reload} />
        ) : !list.data ? (
          online ? <LoadingRows rows={6} label="Loading receipts" /> : <EmptyState icon={ReceiptText} title="Waiting for memoryd" />
        ) : receipts.length === 0 ? (
          <EmptyState icon={ReceiptText} title={filtered ? "No receipts match these filters" : "No receipts yet"}>
            Every time an agent asks for memory, memoryd writes a receipt here first.
          </EmptyState>
        ) : (
          <Table className={cn(list.stale && list.loading && "opacity-60")} aria-busy={list.loading || undefined}>
            <TableHeader className="sticky top-0 z-10 bg-card">
              <TableRow>
                <TableHead className="w-16">Receipt</TableHead>
                <TableHead>Time</TableHead>
                <TableHead>Agent</TableHead>
                <TableHead>Purpose · tool</TableHead>
                <TableHead>Decision</TableHead>
                <TableHead className="text-right">Released</TableHead>
                <TableHead className="text-right">Withheld</TableHead>
                <TableHead>Masked</TableHead>
                <TableHead>Grant</TableHead>
                <TableHead className="text-right">Latency</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {receipts.map((r, i) => (
                <ReceiptRow key={r.seq} r={r} first={i === 0} name={agentName(r.client_id)} onOpen={setOpen} />
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      <ReceiptSheet receipt={open} onOpenChange={(o) => !o && setOpen(null)} />
    </div>
  )
}

/** One receipt. The number is a real button (keyboard and screen readers); the whole row is also clickable with a mouse. */
const ReceiptRow = memo(function ReceiptRow({
  r,
  first,
  name,
  onOpen,
}: {
  r: Receipt
  first: boolean
  name: string
  onOpen: (r: Receipt) => void
}) {
  return (
    <TableRow data-tour={first ? "receipt-latest" : undefined} className="cursor-pointer text-[12.5px]" onClick={() => onOpen(r)}>
      <TableCell className="font-mono text-xs tabular">
        <button
          type="button"
          className="rounded-sm text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
          onClick={(e) => {
            e.stopPropagation()
            onOpen(r)
          }}
          aria-label={`Open receipt ${r.seq}: ${name}, ${DECISION_LABEL[r.decision] ?? r.decision}, ${fmtWhen(r.ts)}`}
        >
          #{r.seq}
        </button>
      </TableCell>
      <TableCell className="whitespace-nowrap tabular">{fmtWhen(r.ts)}</TableCell>
      <TableCell className="font-medium">{name}</TableCell>
      <TableCell>
        {r.purpose ? purposeLabel(r.purpose) : ""}
        {r.tool !== "search_memory" && (
          <span className="font-mono text-xs text-muted-foreground">
            {r.purpose ? " · " : ""}
            {r.tool}
          </span>
        )}
      </TableCell>
      <TableCell>
        <span className="inline-flex items-center gap-1.5">
          <DecisionBadge decision={r.decision} />
          {r.decision !== "allow" && <span className="text-xs text-muted-foreground">{reasonLabel(r.reason)}</span>}
        </span>
      </TableCell>
      <TableCell className="text-right tabular">{r.released.length || "—"}</TableCell>
      <TableCell className="text-right tabular">{r.withheld.count || "—"}</TableCell>
      <TableCell className="text-xs text-muted-foreground">
        {Object.entries(r.masked)
          .map(([k, n]) => `${k} ×${n}`)
          .join(", ") || "—"}
      </TableCell>
      <TableCell className="text-xs text-muted-foreground">
        {r.grant === "policy" ? "policy" : r.grant?.startsWith("consent:") ? "consent" : "—"}
      </TableCell>
      <TableCell className="text-right font-mono text-xs tabular">{r.latency_ms} ms</TableCell>
    </TableRow>
  )
})

function VerifyBanner({ v, onClose }: { v: VerifyResult | { error: string }; onClose: () => void }) {
  const failed = "error" in v || !v.ok
  return (
    <div
      role={failed ? "alert" : "status"}
      className={cn(
        "flex shrink-0 items-start gap-2.5 rounded-lg border px-3 py-2.5 text-[13px]",
        failed ? "border-bad-bd bg-bad-bg text-bad-fg" : "border-ok-bd bg-ok-bg text-ok-fg",
      )}
    >
      {failed ? <TriangleAlert className="mt-0.5 size-4 shrink-0" aria-hidden /> : <CircleCheck className="mt-0.5 size-4 shrink-0" aria-hidden />}
      <div className="min-w-0 flex-1">
        {"error" in v ? (
          <p>Verification failed to run: {v.error}</p>
        ) : v.ok ? (
          <>
            <p className="font-medium">Chain intact · {v.count} receipts verified</p>
            <p className="truncate font-mono text-xs opacity-80" title={v.head ?? ""}>
              head {v.head ?? "—"}
            </p>
          </>
        ) : (
          <>
            <p className="font-medium">
              Chain broken{v.first_bad_seq !== null ? ` at receipt #${v.first_bad_seq}` : ""} · {v.count} receipts checked
            </p>
            {v.detail && <p className="text-xs opacity-90">{v.detail}</p>}
          </>
        )}
      </div>
      <button type="button" onClick={onClose} className="rounded p-0.5 opacity-70 hover:opacity-100" aria-label="Dismiss">
        <X className="size-3.5" />
      </button>
    </div>
  )
}
