import { memo, useMemo, useState } from "react"
import { CircleCheck, Loader2, ReceiptText, ShieldCheck, TriangleAlert, X } from "lucide-react"
import { api, type Decision, type Receipt, type ReceiptWho, type VerifyResult } from "@/lib/api"
import { useAgents, useAppState, useConnection } from "@/lib/app-data"
import { DECISION_LABEL, fmtWhen, purposeLabel, reasonLabel, toolLabel } from "@/lib/format"
import { navigate, replaceRoute, useAsync, useRoute, type Query } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { DecisionBadge, EmptyState, PageHeader } from "@/components/bits"
import { ReceiptSheet, useWho } from "@/components/receipt-detail"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"

const DECISIONS: Decision[] = ["allow", "deny", "pending", "error"]
const WHO: { id: ReceiptWho; label: string }[] = [
  { id: "agent", label: "Your agents" },
  { id: "memory_layer", label: "Memory Layer's agents" },
  { id: "owner", label: "You" },
]
/** Filters set by links from other screens (a workflow, a request, drafting), shown as chips. */
const LINKED = ["workflow", "consent", "tool"] as const

export function ReceiptsView() {
  const route = useRoute()
  const { online } = useConnection()
  const agents = useAgents().data
  const whoOf = useWho()
  const inLog = useAppState((s) => s.status?.receipts)
  const q = (k: string) => route.query.get(k)
  const agent = q("agent") ?? "all"
  const decision = (q("decision") ?? "all") as Decision | "all"
  const who = (q("who") ?? "all") as ReceiptWho | "all"
  const workflow = q("workflow")
  const consent = q("consent")
  const tool = q("tool")
  const seq = Number(q("seq")) || null
  const current: Query = Object.fromEntries(route.query)
  const setFilter = (k: string, v: string | null) => navigate("/receipts", { ...current, seq: null, [k]: v === "all" ? null : v })

  const list = useAsync(
    () =>
      api
        .receipts({
          limit: 500,
          agent: agent === "all" ? undefined : agent,
          decision: decision === "all" ? undefined : decision,
          who: who === "all" ? undefined : who,
          workflow: workflow ?? undefined,
          consent: consent ?? undefined,
          tool: tool ?? undefined,
        })
        .then((d) => d.receipts),
    [agent, decision, who, workflow, consent, tool],
    { enabled: online, refreshOn: ["receipt"] },
  )
  // The open receipt is part of the URL (a link from another screen can open one); fetched alone if not in the list.
  const inList = seq ? (list.data?.find((r) => r.seq === seq) ?? null) : null
  const single = useAsync(() => api.receipt(seq!), [seq], { enabled: online && !!seq && !!list.data && !inList })
  const open: Receipt | null = inList ?? (seq && single.data?.seq === seq ? single.data : null)
  const setOpen = (r: Receipt | null) => replaceRoute("/receipts", { ...current, seq: r ? String(r.seq) : null })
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
  const filtered = agent !== "all" || decision !== "all" || who !== "all" || !!workflow || !!consent || !!tool

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden px-6 pt-4 pb-5">
      <PageHeader
        title="Receipts"
        description="A receipt is memoryd's record of one request or action, written before any answer leaves: who asked, for what, the decision and which moments were released. Never the query or the text. Each includes the hash of the one before it; Verify chain recomputes them all."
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
                {whoOf(id).name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Select value={who} onValueChange={(v) => setFilter("who", v)}>
          <SelectTrigger size="sm" className="w-[190px]" aria-label="Whose receipts">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Everyone</SelectItem>
            {WHO.map((w) => (
              <SelectItem key={w.id} value={w.id}>
                {w.label}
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
        {LINKED.map((k) => {
          const v = q(k)
          if (!v) return null
          const label = k === "workflow" ? "About one workflow" : k === "consent" ? "Under one consent request" : `Only ${toolLabel(v)}s`
          return (
            <span key={k} className="inline-flex h-7 items-center gap-1 rounded-md border bg-muted/40 pr-0.5 pl-2 text-xs">
              {label}
              <button
                type="button"
                className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                onClick={() => setFilter(k, null)}
                aria-label={`Remove the filter: ${label}`}
              >
                <X className="size-3" />
              </button>
            </span>
          )
        })}
        {filtered && (
          <Button variant="ghost" size="sm" onClick={() => navigate("/receipts")}>
            <X /> Clear all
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
            {workflow
              ? "No receipt names this workflow yet. A list of workflows given to an agent is recorded without naming each one."
              : "Every time an agent asks for memory, memoryd writes a receipt here first."}
          </EmptyState>
        ) : (
          <Table className={cn(list.stale && list.loading && "opacity-60")} aria-busy={list.loading || undefined}>
            <TableHeader className="sticky top-0 z-10 bg-card">
              <TableRow>
                <TableHead className="w-16">Receipt</TableHead>
                <TableHead>Time</TableHead>
                <TableHead>Who</TableHead>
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
                <ReceiptRow key={r.seq} r={r} first={i === 0} name={whoOf(r.client_id).name} onOpen={setOpen} />
              ))}
            </TableBody>
          </Table>
        )}
      </div>

      {seq && !open && single.error && (
        <p role="alert" className="text-xs text-bad-fg">
          Receipt #{seq} could not be opened: {single.error.message}
        </p>
      )}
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
