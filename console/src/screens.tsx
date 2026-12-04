// Every screen of the console, in sidebar order. Adding a screen is one entry here: the sidebar, the top bar's title,
// the route and on-demand loading all come from this list.
import { lazy, type ComponentType, type LazyExoticComponent } from "react"
import { Bot, HandHelping, ListFilter, ReceiptText, Repeat, type LucideIcon } from "lucide-react"
import { isWorkflowAgent } from "@/lib/api"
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

function NavCount({ n, tone }: { n: number | null | undefined; tone?: "warn" }) {
  if (n == null || (tone && n === 0)) return null
  return (
    <SidebarMenuBadge className="tabular">
      {tone === "warn" ? (
        <span className="rounded-full border border-warn-bd bg-warn-bg px-1.5 text-xs text-warn-fg">{n}</span>
      ) : (
        fmtNumber(n)
      )}
    </SidebarMenuBadge>
  )
}

function AgentsBadge() {
  const n = useAppState((s) => s.agents.data?.filter((a) => a.status === "active" && !isWorkflowAgent(a.id)).length)
  return <NavCount n={n} />
}

function ReceiptsBadge() {
  return <NavCount n={useAppState((s) => s.status?.receipts)} />
}

function ConsentBadge() {
  return <NavCount n={useAppState((s) => s.pending.data?.length)} tone="warn" />
}

export const SCREENS: Screen[] = [
  screen({
    id: "memory",
    path: "/",
    aliases: ["/memory"],
    label: "Memory",
    icon: ListFilter,
    load: () => import("@/views/memory/memory-view").then((m) => m.MemoryView),
  }),
  screen({
    id: "workflows",
    path: "/workflows",
    label: "Workflows",
    icon: Repeat,
    load: () => import("@/views/workflows").then((m) => m.WorkflowsView),
  }),
  screen({
    id: "agents",
    path: "/agents",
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
    Badge: ReceiptsBadge,
    load: () => import("@/views/receipts").then((m) => m.ReceiptsView),
  }),
  screen({
    id: "consent",
    path: "/consent",
    label: "Consent",
    icon: HandHelping,
    Badge: ConsentBadge,
    load: () => import("@/views/consent").then((m) => m.ConsentView),
  }),
]

export function screenFor(path: string): Screen {
  return SCREENS.find((s) => s.path === path || s.aliases?.includes(path)) ?? SCREENS[0]
}
