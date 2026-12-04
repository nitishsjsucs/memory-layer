import type { ReactNode } from "react"
import { Bot, CircleAlert, HandHelping, ListFilter, ReceiptText, Repeat } from "lucide-react"
import { TRANSPORT } from "@/lib/api"
import { useAppData } from "@/lib/app-data"
import { fmtAgo, fmtNumber } from "@/lib/format"
import { navigate, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Separator } from "@/components/ui/separator"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { StatusDot } from "@/components/bits"
import { Logo } from "@/components/logo"
import { ConnectionBanner, ForgetControl, PauseControl, statusText, statusTone } from "@/components/status"
import { StartDemoButton } from "@/tour/tour"

export type Section = "memory" | "workflows" | "agents" | "receipts" | "consent"

const NAV: { id: Section; path: string; label: string; icon: typeof Bot }[] = [
  { id: "memory", path: "/", label: "Memory", icon: ListFilter },
  { id: "workflows", path: "/workflows", label: "Workflows", icon: Repeat },
  { id: "agents", path: "/agents", label: "Agents", icon: Bot },
  { id: "receipts", path: "/receipts", label: "Receipts", icon: ReceiptText },
  { id: "consent", path: "/consent", label: "Consent", icon: HandHelping },
]

export function ConsoleLayout({ section, children }: { section: Section; children: ReactNode }) {
  const { status, error, pending } = useAppData()
  const title = NAV.find((n) => n.id === section)?.label ?? ""

  return (
    <SidebarProvider className="h-svh min-h-0">
      <Sidebar collapsible="icon" variant="inset">
        <SidebarHeader>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" className="pointer-events-none">
                <Logo />
                <div className="grid flex-1 text-left leading-tight">
                  <span className="truncate text-[13px] font-semibold">Memory Layer</span>
                  <span className="truncate text-[11px] text-muted-foreground">
                    Local only · this Mac{TRANSPORT === "mock" ? " · sample data" : ""}
                  </span>
                </div>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>

        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Workspace</SidebarGroupLabel>
            <SidebarGroupContent>
              <SidebarMenu>
                {NAV.map((n) => {
                  const badge =
                    n.id === "consent" && pending.length > 0 ? (
                      <span className="rounded-full border border-warn-bd bg-warn-bg px-1.5 text-[10.5px] text-warn-fg">
                        {pending.length}
                      </span>
                    ) : n.id === "receipts" && status ? (
                      fmtNumber(status.receipts)
                    ) : n.id === "agents" && status ? (
                      status.agents
                    ) : null
                  return (
                    <SidebarMenuItem key={n.id} data-tour={`nav-${n.id}`}>
                      <SidebarMenuButton isActive={section === n.id} tooltip={n.label} onClick={() => navigate(n.path)}>
                        <n.icon />
                        <span>{n.label}</span>
                      </SidebarMenuButton>
                      {badge !== null && <SidebarMenuBadge className="tabular">{badge}</SidebarMenuBadge>}
                    </SidebarMenuItem>
                  )
                })}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </SidebarContent>

        <SidebarFooter>
          <DaemonCard />
        </SidebarFooter>
      </Sidebar>

      <SidebarInset className="min-h-0 overflow-hidden">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b px-3">
          <SidebarTrigger className="-ml-0.5" />
          <Separator orientation="vertical" className="mx-1 data-[orientation=vertical]:h-4" />
          <nav className="flex items-center gap-1.5 text-[13px]">
            <span className="text-muted-foreground">Memory Layer</span>
            <span className="text-muted-foreground/60">/</span>
            <span className="font-medium">{title}</span>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            <TopStatus />
            <StartDemoButton />
            <span data-tour="forget">
              <ForgetControl />
            </span>
            <span data-tour="pause">
              <PauseControl />
            </span>
          </div>
        </header>
        {error && <ConnectionBanner className="mx-4 mt-3 w-auto" />}
        <div className="min-h-0 flex-1 overflow-hidden">{children}</div>
      </SidebarInset>
    </SidebarProvider>
  )
}

function TopStatus() {
  const { status, error } = useAppData()
  useNow(10_000)
  const tone = statusTone(status, error)
  return (
    <div data-tour="status" className="hidden items-center gap-3 text-xs md:flex">
      {status && !status.capture.ok && !error && (
        <span className="inline-flex items-center gap-1 text-warn-fg" title={status.capture.error ?? ""}>
          <CircleAlert className="size-3.5" /> Capture service unreachable
        </span>
      )}
      <span className="inline-flex items-center gap-2">
        <StatusDot tone={tone} pulse={tone === "ok"} />
        <span className="font-medium">{statusText(status, error)}</span>
        {status && !error && (
          <span className="text-muted-foreground tabular">
            {fmtNumber(status.index.moments)} moments · last ingest {fmtAgo(status.index.last_ingest)}
          </span>
        )}
      </span>
    </div>
  )
}

function DaemonCard() {
  const { status, error } = useAppData()
  const tone = statusTone(status, error)
  const r = status?.resources
  return (
    <div data-tour="daemon" className="rounded-lg border bg-card p-2.5 text-[11.5px] shadow-xs group-data-[collapsible=icon]:hidden">
      <div className="flex items-center gap-2">
        <StatusDot tone={tone} />
        <span className="font-medium">memoryd</span>
        <span className="ml-auto font-mono text-[10.5px] text-muted-foreground">127.0.0.1</span>
      </div>
      {status && !error ? (
        <div className="mt-1.5 space-y-0.5 text-muted-foreground">
          <Row k="Policy" v={`v${status.policy.version} · ${status.policy.sha256.slice(0, 7)}`} />
          <Row
            k="Capture"
            v={
              <span className={cn(!status.capture.ok && "text-warn-fg")}>
                {status.capture.ok ? (r?.capture ? `${r.capture.cpu_pct.toFixed(1)}% CPU · ${Math.round(r.capture.rss_mb)} MB` : "ok") : "unreachable"}
              </span>
            }
          />
          {r?.memoryd && <Row k="memoryd" v={`${r.memoryd.cpu_pct.toFixed(1)}% CPU · ${Math.round(r.memoryd.rss_mb)} MB`} />}
          <Row k="Excluded" v={`${fmtNumber(status.index.excluded_total)} never stored`} />
        </div>
      ) : (
        <p className="mt-1 text-muted-foreground">{error ? "Not connected" : "Connecting…"}</p>
      )}
    </div>
  )
}

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span>{k}</span>
      <span className="truncate text-right font-mono text-[10.5px] text-foreground/80 tabular">{v}</span>
    </div>
  )
}
