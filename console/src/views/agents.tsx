import { memo, useMemo, useState } from "react"
import { Bot, Check, Clock, Eye, KeyRound, Loader2, Plus, ReceiptText, TriangleAlert } from "lucide-react"
import { api, isWorkflowAgent, type Agent, type ConnectResult, type PolicyGrant } from "@/lib/api"
import { refreshAppData, runAction, useAgents, useConnection, usePolicy } from "@/lib/app-data"
import { fmtAgo, fmtIn, fmtWhen, purposeLabel } from "@/lib/format"
import { navigate, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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
import { AgentAvatar, CopyButton, DecisionBadge, EmptyState, PageHeader, Pill, SectionLabel } from "@/components/bits"
import { EndAccessButton } from "@/components/end-access"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"

export function AgentsView() {
  const agentsState = useAgents()
  const { online } = useConnection()
  const [connectOpen, setConnectOpen] = useState(false)
  const agents = useMemo(() => agentsState.data ?? [], [agentsState.data])
  const own = useMemo(() => agents.filter((a) => isWorkflowAgent(a.id)), [agents])
  const sorted = useMemo(
    () =>
      agents
        .filter((a) => !isWorkflowAgent(a.id))
        .sort((a, b) => (a.status === b.status ? a.name.localeCompare(b.name) : a.status === "active" ? -1 : 1)),
    [agents],
  )

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1100px] space-y-4">
        <PageHeader
          title="Agents"
          description="Each agent has its own token and only the purposes you grant. Unknown agents are always denied."
          actions={
            <>
              <StaleNote state={agentsState} />
              <Button size="sm" onClick={() => setConnectOpen(true)} disabled={!online}>
                <Plus /> Connect agent
              </Button>
            </>
          }
        />

        {!agentsState.data && agentsState.error ? (
          <div className="rounded-xl border bg-card">
            <ErrorBlock title="Couldn't load your agents" error={agentsState.error} onRetry={refreshAppData} />
          </div>
        ) : !agentsState.data ? (
          <div className="rounded-xl border bg-card">
            {online ? <LoadingRows rows={3} label="Loading agents" /> : <EmptyState icon={Bot} title="Waiting for memoryd" />}
          </div>
        ) : sorted.length === 0 ? (
          <div className="rounded-xl border border-dashed bg-card">
            <EmptyState icon={Bot} title="No agents connected">
              Connect Claude Code, Cursor or Claude Desktop. Each gets its own token, shown once.
            </EmptyState>
          </div>
        ) : (
          <div data-tour="agent-cards" className="grid gap-3 lg:grid-cols-2">
            {sorted.map((a) => (
              <AgentCard key={a.id} agent={a} />
            ))}
          </div>
        )}
        {own.length > 0 && (
          <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card px-4 py-3 text-[12.5px] shadow-xs">
            <Bot className="size-4 text-sky-600" aria-hidden />
            <div className="min-w-0 flex-1">
              <h2 className="font-semibold">Memory Layer's workflow agents</h2>
              <p className="text-muted-foreground">
                {own.map((a) => a.name.replace("Workflow agent: ", "")).join(", ")}: each its own agent here. They read the same
                apps and sites as your workflow mapping consent, masked the same way, with larger budgets because they read whole
                work sessions. {own.some((a) => a.status === "active") ? "Active." : "Revoked until you start them again."}
              </p>
            </div>
            <Button size="sm" variant="outline" onClick={() => navigate("/workflows", { tab: "agents" })}>
              Manage
            </Button>
          </div>
        )}
      </div>
      <ConnectDialog open={connectOpen} onOpenChange={setConnectOpen} />
    </div>
  )
}

const AgentCard = memo(function AgentCard({ agent }: { agent: Agent }) {
  const policy = usePolicy()
  const now = useNow(15_000)
  const revoked = agent.status !== "active"
  const grants: (PolicyGrant | { purpose: string; scope: string[] })[] = agent.grants.map(
    (p) => policy?.grants[agent.id]?.find((g) => g.purpose === p) ?? { purpose: p, scope: [] },
  )
  const lensPurpose = agent.grants[0] ?? agent.temporary[0]?.purpose ?? policy?.purposes.find((p) => p.requestable)?.id

  return (
    <div className={cn("flex flex-col rounded-xl border bg-card shadow-xs", revoked && "opacity-70")}>
      <div className="flex items-center gap-3 px-4 pt-3.5 pb-3">
        <AgentAvatar name={agent.name} className="size-9 text-xs" revoked={revoked} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-[14px] font-semibold">{agent.name}</h2>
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
      </div>

      <div className="flex-1 space-y-3 border-t px-4 py-3">
        <div className="space-y-1.5">
          <SectionLabel>Standing grants</SectionLabel>
          {grants.length === 0 ? (
            <p className="text-xs text-muted-foreground">None. {revoked ? "" : "It can only ask for requestable purposes."}</p>
          ) : (
            grants.map((g) => (
              <div key={g.purpose} className="rounded-md border bg-muted/30 px-2.5 py-2">
                <p className="text-xs font-semibold">{purposeLabel(g.purpose)}</p>
                {g.scope.length > 0 && (
                  <ul className="mt-1 grid gap-x-3 gap-y-0.5 sm:grid-cols-2">
                    {g.scope.map((l) => (
                      <li key={l} className="flex items-start gap-1.5 text-xs leading-snug text-muted-foreground">
                        <Check className="mt-0.5 size-3 shrink-0" aria-hidden />
                        <span>{l}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))
          )}
        </div>

        <div className="space-y-1.5">
          <SectionLabel>Temporary access</SectionLabel>
          {agent.temporary.length === 0 ? (
            <p className="text-xs text-muted-foreground">None right now.</p>
          ) : (
            agent.temporary.map((t) => (
              <div key={t.consent_id} className="flex items-center gap-2 rounded-md border border-ok-bd bg-ok-bg px-2.5 py-1.5 text-xs">
                <Clock className="size-3.5 text-ok-fg" aria-hidden />
                <span className="font-medium">{purposeLabel(t.purpose)}</span>
                <span className="text-muted-foreground">
                  {t.expires_at ? `ends ${fmtIn(t.expires_at, now)}` : "no expiry"}
                  {t.uses_left !== null ? ` · ${t.uses_left} ${t.uses_left === 1 ? "use" : "uses"} left` : ""}
                </span>
                <EndAccessButton consentId={t.consent_id} agentName={agent.name} purpose={t.purpose} variant="ghost" className="ml-auto" />
              </div>
            ))
          )}
        </div>

        <div className="space-y-1.5">
          <SectionLabel>Last request</SectionLabel>
          {agent.last_request ? (
            <div className="flex items-center gap-2 text-xs">
              <DecisionBadge decision={agent.last_request.decision} />
              <span>{agent.last_request.purpose ? purposeLabel(agent.last_request.purpose) : "my_access"}</span>
              <span className="text-muted-foreground">
                {fmtWhen(agent.last_request.ts)} · {fmtAgo(agent.last_request.ts, now)} · receipt #{agent.last_request.seq}
              </span>
            </div>
          ) : (
            <p className="text-xs text-muted-foreground">No requests yet.</p>
          )}
        </div>
      </div>

      <div className="flex items-center gap-1.5 border-t px-3 py-2">
        {!revoked && lensPurpose && (
          <Button size="xs" variant="outline" onClick={() => navigate("/", { agent: agent.id, purpose: lensPurpose })}>
            <Eye /> See as {agent.name}
          </Button>
        )}
        <Button size="xs" variant="ghost" onClick={() => navigate("/receipts", { agent: agent.id })}>
          <ReceiptText /> Receipts
        </Button>
        {!revoked && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button size="xs" variant="ghost" className="ml-auto text-bad-fg hover:bg-bad-bg hover:text-bad-fg">
                Revoke
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Revoke {agent.name}?</AlertDialogTitle>
                <AlertDialogDescription>
                  Its token stops working immediately and any temporary access ends. Its receipts stay in the log. To use it again
                  you'll need to connect it again and paste a new token.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction
                  className="bg-destructive text-white hover:bg-destructive/90"
                  onClick={() => void runAction(() => api.revokeAgent(agent.id), `${agent.name} revoked`)}
                >
                  Revoke access
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        )}
      </div>
    </div>
  )
})

const PRESETS = [
  { id: "claude_code", name: "Claude Code" },
  { id: "cursor", name: "Cursor" },
  { id: "claude_desktop", name: "Claude Desktop" },
]

const slug = (s: string) =>
  s
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40)

function ConnectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const agents = useAgents().data ?? []
  const [name, setName] = useState("")
  const [id, setId] = useState("")
  const [idTouched, setIdTouched] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [result, setResult] = useState<ConnectResult | null>(null)

  const effectiveId = idTouched ? id : slug(name)
  const existing = agents.find((a) => a.id === effectiveId)

  const reset = () => {
    setName("")
    setId("")
    setIdTouched(false)
    setErr(null)
    setResult(null)
  }

  const submit = async () => {
    setBusy(true)
    setErr(null)
    try {
      const r = await api.connectAgent(effectiveId, name.trim() || effectiveId)
      setResult(r)
      refreshAppData()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        onOpenChange(o)
        if (!o) window.setTimeout(reset, 200)
      }}
    >
      <DialogContent className="sm:max-w-[560px]">
        {!result ? (
          <>
            <DialogHeader>
              <DialogTitle>Connect an agent</DialogTitle>
              <DialogDescription>
                memoryd creates a token for this agent. It starts with no access beyond the grants in your policy.
              </DialogDescription>
            </DialogHeader>
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <Button
                  key={p.id}
                  size="xs"
                  variant={effectiveId === p.id ? "default" : "outline"}
                  onClick={() => {
                    setName(p.name)
                    setId(p.id)
                    setIdTouched(true)
                  }}
                >
                  {p.name}
                </Button>
              ))}
            </div>
            <form
              className="grid gap-3"
              onSubmit={(e) => {
                e.preventDefault()
                if (effectiveId) void submit()
              }}
            >
              <div className="grid gap-1.5">
                <Label htmlFor="agent-name">Name</Label>
                <Input id="agent-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude Code" autoFocus />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="agent-id">Id</Label>
                <Input
                  id="agent-id"
                  value={effectiveId}
                  onChange={(e) => {
                    setIdTouched(true)
                    setId(e.target.value)
                  }}
                  placeholder="claude_code"
                  className="font-mono"
                />
                <p className="text-xs text-muted-foreground">Grants in policy.yaml are keyed by this id.</p>
              </div>
              {existing && (
                <p className="flex items-start gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-2 text-xs text-warn-fg">
                  <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
                  {existing.name} is already connected. Continuing rotates its token: the old one stops working.
                </p>
              )}
              {err && (
                <p role="alert" className="text-xs text-bad-fg">
                  {err}
                </p>
              )}
              <DialogFooter>
                <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={!effectiveId || busy}>
                  {busy ? <Loader2 className="animate-spin" /> : <KeyRound />}
                  {existing ? "Rotate token" : "Create token"}
                </Button>
              </DialogFooter>
            </form>
          </>
        ) : (
          <ConnectResultView r={result} onDone={() => onOpenChange(false)} />
        )}
      </DialogContent>
    </Dialog>
  )
}

const asText = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2))

function ConnectResultView({ r, onDone }: { r: ConnectResult; onDone: () => void }) {
  const snippets = [
    { key: "claude_code", label: "Claude Code", hint: "Run in a terminal.", text: asText(r.snippets.claude_code) },
    { key: "cursor", label: "Cursor", hint: "Add to ~/.cursor/mcp.json.", text: asText(r.snippets.cursor) },
    {
      key: "claude_desktop",
      label: "Claude Desktop",
      hint: "Add to claude_desktop_config.json, then restart Claude Desktop.",
      text: asText(r.snippets.claude_desktop),
    },
  ]
  const first = snippets.find((s) => s.key === r.id)?.key ?? "claude_code"
  return (
    <>
      <DialogHeader>
        <DialogTitle>{r.name} is connected</DialogTitle>
        <DialogDescription>Copy the token now. memoryd keeps only its hash, so it can't be shown again.</DialogDescription>
      </DialogHeader>
      <div className="space-y-1.5">
        <Label>Token</Label>
        <div className="flex items-center gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-2">
          <code className="min-w-0 flex-1 font-mono text-xs break-all">{r.token}</code>
          <CopyButton text={r.token} ariaLabel="Copy the token" />
        </div>
      </div>
      <Tabs defaultValue={first} className="min-w-0">
        <TabsList className="h-8">
          {snippets.map((s) => (
            <TabsTrigger key={s.key} value={s.key} className="text-xs">
              {s.label}
            </TabsTrigger>
          ))}
        </TabsList>
        {snippets.map((s) => (
          <TabsContent key={s.key} value={s.key} className="min-w-0 space-y-1.5">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>{s.hint}</span>
              <CopyButton text={s.text} ariaLabel={`Copy the ${s.label} snippet`} />
            </div>
            <pre className="max-h-56 overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-xs leading-relaxed break-all whitespace-pre-wrap text-zinc-50">
              {s.text}
            </pre>
          </TabsContent>
        ))}
      </Tabs>
      <DialogFooter>
        <Button size="sm" onClick={onDone}>
          Done
        </Button>
      </DialogFooter>
    </>
  )
}

