// One outside agent: what it may read and why, what it is waiting for, what it got, and how to see what it sees.
import { useMemo, useState, type ReactNode } from "react"
import { ArrowLeft, Check, ChevronDown, Clock, Eye, History, Inbox, ReceiptText } from "lucide-react"
import { api, type Agent, type PolicyGrant, type Receipt } from "@/lib/api"
import { runAction, useConnection, usePending, usePolicy } from "@/lib/app-data"
import { fmtAgo, fmtIn, purposeLabel } from "@/lib/format"
import { href, navigate, useAsync, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { AgentAvatar, EmptyState, Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ConsentCard } from "@/components/consent-card"
import { EndAccessButton } from "@/components/end-access"
import { CompactReceipt, ReceiptSheet } from "@/components/receipt-detail"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { accessFor } from "@/views/memory/see-as"
import { HistoryTable, useConsentHistory } from "./requests"

export function AgentPage({ agent, highlight }: { agent: Agent; highlight: string | null }) {
  const now = useNow(15_000)
  const revoked = agent.status !== "active"
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <a href={href("/agents")} className="item-link inline-flex items-center gap-1 text-xs text-muted-foreground">
          <ArrowLeft className="size-3.5" aria-hidden /> All agents
        </a>
      </div>
      <header className="flex flex-wrap items-center gap-3">
        <AgentAvatar name={agent.name} className="size-10 text-sm" revoked={revoked} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-lg font-semibold tracking-tight">{agent.name}</h2>
            {revoked ? (
              <Pill tone="muted">Revoked</Pill>
            ) : (
              <Pill tone="ok" dot>
                Active
              </Pill>
            )}
          </div>
          <p className="truncate text-xs text-muted-foreground">
            <span className="font-mono">{agent.id}</span> · connected {fmtAgo(agent.created_at, now)}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {!revoked && <SeeAs agent={agent} />}
          <Button size="sm" variant="outline" asChild>
            <a href={href("/receipts", { agent: agent.id })}>
              <ReceiptText /> All its receipts
            </a>
          </Button>
          {!revoked && <RevokeButton agent={agent} />}
        </div>
      </header>

      <Waiting agent={agent} highlight={highlight} />
      <div className="grid grid-cols-1 gap-4 @3xl/main:grid-cols-2">
        <Grants agent={agent} />
        <Temporary agent={agent} now={now} />
      </div>
      <RecentReceipts agent={agent} />
      <PastRequests agent={agent} highlight={highlight} />
    </div>
  )
}

function Panel({ id, title, right, children, className }: { id: string; title: string; right?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section aria-labelledby={id} className={cn("rounded-xl border bg-card shadow-xs", className)}>
      <div className="flex items-center gap-2 border-b px-4 py-2.5">
        <h3 id={id} className="text-[13px] font-semibold">
          {title}
        </h3>
        {right && <div className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">{right}</div>}
      </div>
      {children}
    </section>
  )
}

/* ------------------------------------------------------------------ header actions */

/** Open Memory as this agent would see it, for one purpose. A dry run: nothing is released and no receipt is written. */
function SeeAs({ agent }: { agent: Agent }) {
  const policy = usePolicy()
  const purposes = useMemo(() => {
    const ids = new Set<string>([...agent.grants, ...agent.temporary.map((t) => t.purpose)])
    for (const p of policy?.purposes ?? []) if (p.requestable) ids.add(p.id)
    return [...ids]
  }, [agent, policy])
  if (!purposes.length) return null
  const open = (purpose: string) => navigate("/memory", { agent: agent.id, purpose })
  if (purposes.length === 1)
    return (
      <Button size="sm" variant="outline" onClick={() => open(purposes[0])}>
        <Eye /> See as {agent.name}
      </Button>
    )
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline">
          <Eye /> See as {agent.name} <ChevronDown className="opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-[300px]">
        <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
          Show your memory as {agent.name} would get it for one purpose. Nothing is released and no receipt is written.
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {purposes.map((p) => {
          const a = accessFor(agent, p, policy)
          return (
            <DropdownMenuItem key={p} onSelect={() => open(p)} className="text-[13px]">
              <span className="flex-1">{purposeLabel(p)}</span>
              <Pill tone={a.tone}>{a.label}</Pill>
            </DropdownMenuItem>
          )
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function RevokeButton({ agent }: { agent: Agent }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button size="sm" variant="ghost" className="text-bad-fg hover:bg-bad-bg hover:text-bad-fg" onClick={() => setOpen(true)}>
        Revoke
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`Revoke ${agent.name}?`}
        confirmLabel="Revoke access"
        destructive
        onConfirm={() => void runAction(() => api.revokeAgent(agent.id), `${agent.name} revoked`)}
      >
        <p>
          Its token stops working immediately and any temporary access ends. Its receipts stay in the log. To use it again you
          connect it again and paste a new token.
        </p>
      </ConfirmDialog>
    </>
  )
}

/* ------------------------------------------------------------------ sections */

function Waiting({ agent, highlight }: { agent: Agent; highlight: string | null }) {
  const pending = usePending()
  const mine = (pending.data ?? []).filter((c) => c.client_id === agent.id)
  if (!mine.length) return null
  return (
    <section aria-labelledby="agent-waiting" className="space-y-2">
      <h3 id="agent-waiting" className="text-[13px] font-semibold text-warn-fg">
        {mine.length === 1 ? "1 request waits for you" : `${mine.length} requests wait for you`}
      </h3>
      <div className="grid grid-cols-1 gap-3 @2xl/main:grid-cols-2">
        {mine.map((c) => (
          <ConsentCard key={c.id} consent={c} highlight={c.id === highlight} />
        ))}
      </div>
    </section>
  )
}

function Grants({ agent }: { agent: Agent }) {
  const policy = usePolicy()
  const grants: (PolicyGrant | { purpose: string; scope: string[]; description?: string })[] = agent.grants.map(
    (p) => policy?.grants[agent.id]?.find((g) => g.purpose === p) ?? { purpose: p, scope: [] },
  )
  return (
    <Panel id="agent-grants" title="Standing grants">
      <div className="space-y-2.5 px-4 py-3">
        <p className="text-xs text-muted-foreground">
          A <b className="font-medium text-foreground">grant</b> is access you set in your policy file: for one purpose, this
          agent may read what the lines below allow without asking you first. Anything else is refused, unless
          it asks for a purpose your policy lets agents ask for and you approve.
        </p>
        {grants.length === 0 ? (
          <p className="text-[13px]">None. {agent.name} can only ask you.</p>
        ) : (
          grants.map((g) => (
            <div key={g.purpose} className="rounded-md border bg-muted/30 px-3 py-2">
              <p className="text-[13px] font-semibold">{purposeLabel(g.purpose)}</p>
              {g.description && <p className="text-xs text-muted-foreground">{g.description}</p>}
              {g.scope.length > 0 && (
                <ul className="mt-1 space-y-0.5">
                  {g.scope.map((l) => (
                    <li key={l} className="flex items-start gap-1.5 text-xs leading-snug">
                      <Check className="mt-0.5 size-3 shrink-0 text-muted-foreground" aria-hidden />
                      <span>{l}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ))
        )}
      </div>
    </Panel>
  )
}

function Temporary({ agent, now }: { agent: Agent; now: number }) {
  return (
    <Panel id="agent-temporary" title="Temporary access">
      <div className="space-y-2.5 px-4 py-3">
        <p className="text-xs text-muted-foreground">Access you approved when it asked. It ends by itself at the time shown, or when you end it.</p>
        {agent.temporary.length === 0 ? (
          <p className="text-[13px]">None right now.</p>
        ) : (
          agent.temporary.map((t) => (
            <div key={t.consent_id} className="flex flex-wrap items-center gap-2 rounded-md border border-ok-bd bg-ok-bg px-3 py-2 text-[13px]">
              <Clock className="size-3.5 text-ok-fg" aria-hidden />
              <span className="font-medium">{purposeLabel(t.purpose)}</span>
              <span className="text-xs text-muted-foreground">
                {t.expires_at ? `ends ${fmtIn(t.expires_at, now)}` : "no end time"}
                {t.uses_left !== null ? ` · ${t.uses_left} ${t.uses_left === 1 ? "use" : "uses"} left` : ""}
              </span>
              <span className="ml-auto flex items-center gap-1">
                <a href={href("/receipts", { consent: t.consent_id })} className="item-link px-1 text-xs text-muted-foreground">
                  Receipts
                </a>
                <EndAccessButton consentId={t.consent_id} agentName={agent.name} purpose={t.purpose} />
              </span>
            </div>
          ))
        )}
      </div>
    </Panel>
  )
}

function RecentReceipts({ agent }: { agent: Agent }) {
  const { online } = useConnection()
  const list = useAsync(() => api.receipts({ agent: agent.id, limit: 15 }).then((d) => d.receipts), [agent.id], {
    enabled: online,
    refreshOn: ["receipt"],
  })
  const [open, setOpen] = useState<Receipt | null>(null)
  const rows = list.data ?? []
  return (
    <Panel
      id="agent-receipts"
      title="Recent receipts"
      right={
        <>
          <StaleNote state={list} />
          <a href={href("/receipts", { agent: agent.id })} className="item-link">
            All receipts
          </a>
        </>
      }
    >
      <p className="px-4 pt-2.5 text-xs text-muted-foreground">
        A receipt is memoryd's record of one request, written before the answer goes out: what was asked for, the decision,
        and which moments were released. Never the query or the text.
      </p>
      <div className="p-2">
        {!list.data && list.error ? (
          <ErrorBlock title="Couldn't load receipts" error={list.error} onRetry={list.reload} />
        ) : !list.data ? (
          <LoadingRows rows={3} label="Loading receipts" />
        ) : rows.length === 0 ? (
          <EmptyState icon={ReceiptText} title={`${agent.name} has not asked for anything yet`} />
        ) : (
          rows.map((r) => <CompactReceipt key={r.seq} r={r} onClick={() => setOpen(r)} />)
        )}
      </div>
      <ReceiptSheet receipt={open} onOpenChange={(o) => !o && setOpen(null)} />
    </Panel>
  )
}

function PastRequests({ agent, highlight }: { agent: Agent; highlight: string | null }) {
  const { online } = useConnection()
  const history = useConsentHistory(online)
  const rows = (history.data ?? []).filter((c) => c.client_id === agent.id)
  return (
    <Panel
      id="agent-past"
      title="Past requests"
      right={
        <>
          <StaleNote state={history} />
          <a href={href("/agents", { view: "requests" })} className="item-link">
            All requests
          </a>
        </>
      }
    >
      {!history.data && history.error ? (
        <ErrorBlock title="Couldn't load past requests" error={history.error} onRetry={history.reload} />
      ) : !history.data ? (
        <LoadingRows rows={2} label="Loading past requests" />
      ) : rows.length === 0 ? (
        <EmptyState icon={highlight ? Inbox : History} title="No decided requests">
          {agent.name}'s requests appear here once you approve or deny them, or they expire.
        </EmptyState>
      ) : (
        <HistoryTable rows={rows} highlight={highlight} />
      )}
    </Panel>
  )
}
