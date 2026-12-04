// Every screen of the console, in sidebar order. Adding a screen is one entry here: the sidebar, the top bar's title,
// the route and on-demand loading all come from this list.
import { lazy, type ComponentType, type LazyExoticComponent } from "react"
import { Bot, FolderKanban, House, ListFilter, ReceiptText, Repeat, Sparkles, Users, Wand2, type LucideIcon } from "lucide-react"
import { isOwnAgent } from "@/lib/api"
import { useAppState } from "@/lib/app-data"
import { fmtNumber } from "@/lib/format"
import { SidebarMenuBadge } from "@/components/ui/sidebar"

export interface Screen {
  /** Stable id. The sidebar item carries `data-tour="nav-<id>"`. */
  id: string
  /** Hash path, e.g. "/receipts". The first screen is also what "/" and unknown paths show. */
  path: string
  /** Other paths that open this screen. */
  aliases?: string[]
  label: string
  icon: LucideIcon
  /** A count beside the sidebar item. Its own component, so it redraws only when its number does. */
  Badge?: ComponentType
  /** The screen, loaded the first time it is opened. */
  Component: LazyExoticComponent<ComponentType>
}

function screen(s: Omit<Screen, "Component"> & { load: () => Promise<ComponentType> }): Screen {
  const { load, ...rest } = s
  return { ...rest, Component: lazy(() => load().then((C) => ({ default: C }))) }
}

function NavCount({ n, tone, label }: { n: number | null | undefined; tone?: "warn"; label: string }) {
  if (n == null || n === 0) return null
  return (
    <SidebarMenuBadge className="tabular">
      <span aria-hidden>
        {tone === "warn" ? (
          <span className="rounded-full border border-warn-bd bg-warn-bg px-1.5 text-xs text-warn-fg">{n}</span>
        ) : (
          fmtNumber(n)
        )}
      </span>
      <span className="sr-only">{label}</span>
    </SidebarMenuBadge>
  )
}

/** Requests waiting for a decision (warn), else how many outside agents are connected. */
function AgentsBadge() {
  const waiting = useAppState((s) => s.pending.data?.length ?? 0)
  const n = useAppState((s) => s.agents.data?.filter((a) => a.status === "active" && !isOwnAgent(a)).length)
  return waiting ? (
    <NavCount n={waiting} tone="warn" label={`${waiting} ${waiting === 1 ? "request" : "requests"} waiting for you`} />
  ) : (
    <NavCount n={n} label={`${n} connected`} />
  )
}

function WorkflowsBadge() {
  const n = useAppState((s) => s.status?.workflows?.unreviewed)
  return <NavCount n={n} label={`${n} not reviewed`} />
}

// In the order the product is used: what needs you, how you work, your memory, who can read it, the record of reads.
// Later screens (an assistant panel, Automations, Skills, Team) slot in as entries here.
export const SCREENS: Screen[] = [
  screen({
    id: "home",
    path: "/",
    aliases: ["/home"],
    label: "Home",
    icon: House,
    load: () => import("@/views/home").then((m) => m.HomeView),
  }),
  screen({
    id: "workflows",
    path: "/workflows",
    label: "Workflows",
    icon: Repeat,
    Badge: WorkflowsBadge,
    load: () => import("@/views/workflows").then((m) => m.WorkflowsView),
  }),
  screen({
    id: "memory",
    path: "/memory",
    label: "Memory",
    icon: ListFilter,
    load: () => import("@/views/memory/memory-view").then((m) => m.MemoryView),
  }),
  screen({
    id: "agents",
    path: "/agents",
    aliases: ["/consent"],
    label: "Agents",
    icon: Bot,
    Badge: AgentsBadge,
    load: () => import("@/views/agents").then((m) => m.AgentsView),
  }),
  screen({
    id: "receipts",
    path: "/receipts",
    label: "Receipts",
    icon: ReceiptText,
    load: () => import("@/views/receipts").then((m) => m.ReceiptsView),
  }),
  // skill learning: learned and workflow skill drafts, installed skills, and the skill learner
  screen({
    id: "skills",
    path: "/skills",
    label: "Skills",
    icon: Sparkles,
    load: () => import("@/views/skills").then((m) => m.SkillsView),
  }),
  // Automate my work: the automation finder's proposals and the automations you approved.
  screen({
    id: "automations",
    path: "/automations",
    label: "Automations",
    icon: Wand2,
    load: () => import("@/views/automations").then((m) => m.AutomationsView),
  }),
  // Team: learning from each other's workflows (views/team)
  screen({
    id: "team",
    path: "/team",
    label: "Team",
    icon: Users,
    load: () => import("@/views/team").then((m) => m.TeamView),
  }),
  // Shared project context: your projects, teammates' notes for them and the project agent's drafts (views/projects)
  screen({
    id: "projects",
    path: "/projects",
    label: "Projects",
    icon: FolderKanban,
    load: () => import("@/views/projects").then((m) => m.ProjectsView),
  }),
]

export function screenFor(path: string): Screen {
  return SCREENS.find((s) => s.path === path || s.aliases?.includes(path)) ?? SCREENS[0]
}
