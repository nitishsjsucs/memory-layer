// The Workflows screen: the catalog, Memory Layer's workflow agents, and a day's sessions, as three tabs.
import { Bot, CalendarDays, Loader2, Repeat } from "lucide-react"
import { navigate, useRoute } from "@/lib/hooks"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { PageHeader } from "@/components/bits"
import { AgentStrip, WorkflowAgentsPanel } from "./agents-panel"
import { CatalogPanel } from "./catalog"
import { WorkflowDayPanel } from "./day"
import { useWorkflowAgents } from "./use-workflow-agents"

type Tab = "catalog" | "agents" | "day"

const TABS = [
  { id: "catalog", label: "Workflows", icon: Repeat },
  { id: "agents", label: "Workflow agents", icon: Bot },
  { id: "day", label: "A day", icon: CalendarDays },
] as const

export function WorkflowsView() {
  const { query } = useRoute()
  const q = query.get("tab")
  const tab: Tab = q === "agents" || q === "day" ? q : "catalog"
  const agents = useWorkflowAgents()
  const running = !!agents.data?.running

  return (
    <div className="h-full overflow-y-auto px-6 pt-4 pb-6">
      <Tabs
        value={tab}
        onValueChange={(v) => navigate("/workflows", { tab: v === "catalog" ? null : v })}
        className="mx-auto max-w-[1180px] gap-4"
      >
        <PageHeader
          title="Workflows"
          description="How you work, as context for your agents: the jobs you repeat, mapped by Memory Layer's workflow agents and checked word for word against your own memory. An outside agent gets a workflow only after you review it, and only through the access you gave it."
          actions={
            <TabsList aria-label="Workflows views">
              {TABS.map(({ id, label, icon: Icon }) => (
                <TabsTrigger key={id} value={id} data-tour={`workflow-tab-${id}`} className="px-2.5 text-[12.5px]">
                  <Icon className="size-3.5" aria-hidden /> {label}
                  {id === "agents" && running && (
                    <>
                      <Loader2 className="size-3 animate-spin text-sky-600" aria-hidden />
                      <span className="sr-only">(working)</span>
                    </>
                  )}
                </TabsTrigger>
              ))}
            </TabsList>
          }
        />

        {tab !== "agents" && agents.data && <AgentStrip status={agents.data} />}

        <TabsContent value="catalog">
          <CatalogPanel agents={agents.data} />
        </TabsContent>
        <TabsContent value="agents">
          <WorkflowAgentsPanel agents={agents} />
        </TabsContent>
        <TabsContent value="day">
          <WorkflowDayPanel />
        </TabsContent>
      </Tabs>
    </div>
  )
}
