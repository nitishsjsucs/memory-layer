// Agents: the outside agents connected to memoryd, one page each, and every consent request in one list.
//   #/agents                      the list
//   #/agents?agent=<id>           one agent's page (&request=<consent id> points at one of its requests)
//   #/agents?view=requests        every request (#/consent still lands here)
//   #/agents?connect=1            the list with the Connect dialog open
import { Fragment, memo, useMemo } from "react"
import { Bot, ChevronRight, Clock, Plus } from "lucide-react"
import { isOwnAgent, type Agent } from "@/lib/api"
import { refreshAppData, useAgents, useConnection, useOwnPrefixes, usePending } from "@/lib/app-data"
import { fmtAgo, fmtIn, purposeLabel, toolLabel } from "@/lib/format"
import { href, navigate, replaceRoute, useNow, useRoute } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { AgentAvatar, DecisionBadge, EmptyState, PageHeader, Pill } from "@/components/bits"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { panel } from "@/views/assistant/store"
import { AgentPage } from "./agent-page"
import { ConnectDialog } from "./connect"
import { RequestsView } from "./requests"

const NO_AGENTS: Agent[] = []

export function AgentsView() {
  const route = useRoute()
  const agentsState = useAgents()
  const { online } = useConnection()
  const pending = usePending().data ?? []
  const agents = agentsState.data ?? NO_AGENTS
  const requests = route.path === "/consent" || route.query.get("view") === "requests"
  const agentId = route.query.get("agent")
  const highlight = route.query.get("request")
  const connectOpen = route.query.get("connect") === "1"
  const agent = agentId ? agents.find((a) => a.id === agentId && !isOwnAgent(a)) : undefined

  const tab = requests ? "requests" : "agents"
  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <div className="mx-auto max-w-[1100px] space-y-4">
        <PageHeader
          title="Agents"
          description="The outside agents you connected. Each has its own token and gets only what its grants, or your approval, allow."
          actions={
            <>
              <StaleNote state={agentsState} />
              <Button size="sm" onClick={() => navigate("/agents", { connect: "1" })} disabled={!online}>
                <Plus /> Connect agent
              </Button>
            </>
          }
        />
        <nav aria-label="Agents sections" className="flex gap-1 border-b">
          <TabLink to={href("/agents")} current={tab === "agents" && !agentId}>
            All agents
          </TabLink>
          <TabLink to={href("/agents", { view: "requests" })} current={tab === "requests"}>
            Requests
            {pending.length > 0 && <Pill tone="warn">{pending.length} waiting</Pill>}
          </TabLink>
          {agent && (
            <TabLink to={href("/agents", { agent: agent.id })} current>
              {agent.name}
            </TabLink>
          )}
        </nav>

        {requests ? (
          <RequestsView highlight={highlight} />
        ) : !agentsState.data && agentsState.error ? (
          <div className="rounded-xl border bg-card">
            <ErrorBlock title="Couldn't load your agents" error={agentsState.error} onRetry={refreshAppData} />
          </div>
        ) : !agentsState.data ? (
          <div className="rounded-xl border bg-card">
            {online ? <LoadingRows rows={3} label="Loading agents" /> : <EmptyState icon={Bot} title="Waiting for memoryd" />}
          </div>
        ) : agentId ? (
          agent ? (
            <AgentPage agent={agent} highlight={highlight} />
          ) : (
            <div className="rounded-xl border border-dashed bg-card">
              <EmptyState icon={Bot} title="No outside agent has this id" action={<Button size="sm" variant="outline" onClick={() => navigate("/agents")}>All agents</Button>}>
                <span className="font-mono">{agentId}</span> is not connected
                {agents.some((a) => a.id === agentId) ? (
                  <>
                    : it is one of Memory Layer's own agents. <ManagedWhere />
                  </>
                ) : (
                  "."
                )}
              </EmptyState>
            </div>
          )
        ) : (
          <AgentList agents={agents} />
        )}
      </div>
      <ConnectDialog
        open={connectOpen}
        onOpenChange={(o) => {
          if (!o) replaceRoute(route.path, { ...Object.fromEntries(route.query), connect: null })
        }}
      />
    </div>
  )
}

function TabLink({ to, current, children }: { to: string; current: boolean; children: React.ReactNode }) {
  return (
    <a
      href={to}
      aria-current={current ? "page" : undefined}
      className={cn(
        "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-1.5 text-[13px] font-medium",
        current ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
      )}
    >
      {children}
    </a>
  )
}

function AgentList({ agents }: { agents: Agent[] }) {
  const pending = usePending().data ?? []
  const outside = useMemo(
    () =>
      agents
        .filter((a) => !isOwnAgent(a))
        .sort((a, b) => (a.status === b.status ? a.name.localeCompare(b.name) : a.status === "active" ? -1 : 1)),
    [agents],
  )
  const own = useMemo(() => agents.filter(isOwnAgent), [agents])
  return (
    <div className="space-y-4">
      {outside.length === 0 ? (
        <div className="rounded-xl border border-dashed bg-card">
          <EmptyState
            icon={Bot}
            title="No agents connected"
            action={
              <Button size="sm" onClick={() => navigate("/agents", { connect: "1" })}>
                <Plus /> Connect agent
              </Button>
            }
          >
            Connect Claude Code, Cursor or Claude Desktop. Each gets its own token, shown once.
          </EmptyState>
        </div>
      ) : (
        <div data-tour="agent-cards" className="grid grid-cols-1 gap-3 @3xl/main:grid-cols-2">
          {outside.map((a) => (
            <AgentCard key={a.id} agent={a} waiting={pending.filter((c) => c.client_id === a.id).length} />
          ))}
        </div>
      )}
      {own.length > 0 && <OwnAgentsNote own={own} />}
    </div>
  )
}

const WORKFLOW_AGENT = "Workflow agent: "

/** "the workflow agents (Discover, Review), Skill learner and Your assistant": every own agent by its name. */
function ownNames(own: Agent[]): string {
  const workflow = own.filter((a) => a.name.startsWith(WORKFLOW_AGENT)).map((a) => a.name.slice(WORKFLOW_AGENT.length))
  const names = [
    ...(workflow.length ? [`the workflow agents (${workflow.join(", ")})`] : []),
    ...own.filter((a) => !a.name.startsWith(WORKFLOW_AGENT)).map((a) => a.name),
  ]
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0]
}

/** Memory Layer's own agents, as memoryd lists them, and where each kind is managed. */
function OwnAgentsNote({ own }: { own: Agent[] }) {
  const prefixes = useOwnPrefixes()
  const names = ownNames(own)
  return (
    <div className="flex items-start gap-3 rounded-xl border bg-card px-4 py-3 text-[13px] shadow-xs">
      <Bot className="mt-0.5 size-4 shrink-0 text-sky-600" aria-hidden />
      <div className="min-w-0 flex-1 space-y-1">
        <h2 className="font-semibold">Memory Layer's own agents are not listed here</h2>
        <p className="text-xs text-muted-foreground">
          {names.charAt(0).toUpperCase() + names.slice(1)}. They pass the same gate and write receipts like any agent, but are not
          counted as yours. memoryd tells them apart by their ids
          {prefixes.length > 0 && <>, which start with {prefixes.map((p) => `“${p}”`).join(" or ")}</>}, and no outside agent can be
          connected under such an id.
        </p>
        <p className="text-xs">
          <ManagedWhere />
        </p>
      </div>
    </div>
  )
}

const MANAGED: [string, string][] = [
  ["Workflows", href("/workflows", { tab: "agents" })],
  ["Skills", href("/skills")],
  ["Automations", href("/automations")],
  ["Team", href("/team")],
  ["Projects", href("/projects")],
]

/** Where Memory Layer's own agents are managed: each on the screen of the feature it serves. */
function ManagedWhere() {
  return (
    <>
      Managed on{" "}
      {MANAGED.map(([label, to], i) => (
        <Fragment key={label}>
          <a href={to} className="item-link underline">
            {label}
          </a>
          {i < MANAGED.length - 2 ? ", " : i === MANAGED.length - 2 ? " and " : ""}
        </Fragment>
      ))}
      , and in the{" "}
      <button type="button" className="item-link cursor-pointer underline" onClick={() => panel.open()}>
        assistant panel
      </button>
      .
    </>
  )
}

const AgentCard = memo(function AgentCard({ agent, waiting }: { agent: Agent; waiting: number }) {
  const now = useNow(15_000)
  const revoked = agent.status !== "active"
  const last = agent.last_request
  return (
    <div className={cn("relative flex flex-col rounded-xl border bg-card shadow-xs hover:border-foreground/30", revoked && "opacity-70")}>
      <div className="flex items-center gap-3 px-4 pt-3.5 pb-3">
        <AgentAvatar name={agent.name} className="size-9 text-xs" revoked={revoked} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-[14px] font-semibold">
              <a href={href("/agents", { agent: agent.id })} className="after:absolute after:inset-0 after:rounded-xl focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-ring">
                {agent.name}
              </a>
            </h2>
            {revoked ? (
              <Pill tone="muted">Revoked</Pill>
            ) : (
              <Pill tone="ok" dot>
                Active
              </Pill>
            )}
            {waiting > 0 && <Pill tone="warn">{waiting === 1 ? "1 request waits" : `${waiting} requests wait`}</Pill>}
          </div>
          <p className="truncate text-xs text-muted-foreground">
            <span className="font-mono">{agent.id}</span> · connected {fmtAgo(agent.created_at, now)}
          </p>
        </div>
        <ChevronRight className="size-4 text-muted-foreground" aria-hidden />
      </div>
      <dl className="grid gap-1.5 border-t px-4 py-3 text-xs">
        <div className="flex gap-2">
          <dt className="w-28 shrink-0 text-muted-foreground">Standing grants</dt>
          <dd>{agent.grants.length ? agent.grants.map(purposeLabel).join(", ") : "None"}</dd>
        </div>
        <div className="flex gap-2">
          <dt className="w-28 shrink-0 text-muted-foreground">Temporary access</dt>
          <dd className="flex flex-wrap gap-x-3">
            {agent.temporary.length
              ? agent.temporary.map((t) => (
                  <span key={t.consent_id} className="inline-flex items-center gap-1">
                    <Clock className="size-3 text-ok-fg" aria-hidden />
                    {purposeLabel(t.purpose)}
                    {t.expires_at ? `, ends ${fmtIn(t.expires_at, now)}` : ""}
                  </span>
                ))
              : "None right now"}
          </dd>
        </div>
        <div className="flex items-center gap-2">
          <dt className="w-28 shrink-0 text-muted-foreground">Last request</dt>
          <dd className="flex min-w-0 items-center gap-1.5">
            {last ? (
              <>
                <DecisionBadge decision={last.decision} />
                <span className="truncate">
                  {last.purpose ? purposeLabel(last.purpose) : toolLabel(last.tool ?? "my_access")} · {fmtAgo(last.ts, now)}
                </span>
              </>
            ) : (
              "None yet"
            )}
          </dd>
        </div>
      </dl>
    </div>
  )
})
