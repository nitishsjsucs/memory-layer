import type { ReactNode } from "react"
import { CircleAlert, Play } from "lucide-react"
import { useAppState, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtNumber } from "@/lib/format"
import { navigate, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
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
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"
import { StatusDot } from "@/components/bits"
import { Logo } from "@/components/logo"
import { ConnectionBanner, ForgetControl, LiveBadge, PauseControl, statusText, statusTone } from "@/components/status"
import { SCREENS, type Screen } from "@/screens"
import { tour, useTour } from "@/tour/store"
import { AssistantButton, AssistantDock } from "@/views/assistant" // the owner's assistant: top-bar button, docked panel

/** Sidebar, top bar (status, demo, forget, pause) and the current screen. Screens come from `src/screens.tsx`. */
export function ConsoleLayout({ screen, children }: { screen: Screen; children: ReactNode }) {
  return (
    <SidebarProvider className="h-svh min-h-0">
      <Sidebar collapsible="icon" variant="inset">
        <SidebarHeader>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" className="pointer-events-none" asChild>
                <div>
                  <Logo />
                  <div className="grid flex-1 text-left leading-tight">
                    <span className="truncate text-[13px] font-semibold">Memory Layer</span>
                    <span className="truncate text-xs text-muted-foreground">Local only · this Mac</span>
                  </div>
                </div>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>

        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupLabel>Workspace</SidebarGroupLabel>
            <SidebarGroupContent>
              <nav aria-label="Screens">
                <SidebarMenu>
                  {SCREENS.map((s) => (
                    <SidebarMenuItem key={s.id} data-tour={`nav-${s.id}`}>
                      <SidebarMenuButton
                        isActive={s.id === screen.id}
                        aria-current={s.id === screen.id ? "page" : undefined}
                        tooltip={s.label}
                        onClick={() => navigate(s.path)}
                      >
                        <s.icon />
                        <span>{s.label}</span>
                      </SidebarMenuButton>
                      {s.Badge && <s.Badge />}
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </nav>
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
          <div className="flex items-center gap-1.5 text-[13px]">
            <span className="text-muted-foreground">Memory Layer</span>
            <span className="text-muted-foreground/60" aria-hidden>
              /
            </span>
            <span className="font-medium">{screen.label}</span>
          </div>
          <div className="ml-auto flex items-center gap-3">
            <TopStatus />
            <StartDemoButton />
            <span data-tour="forget">
              <ForgetControl />
            </span>
            <span data-tour="pause">
              <PauseControl />
            </span>
            <AssistantButton />
          </div>
        </header>
        <TopBanner />
        <main className="min-h-0 flex-1 overflow-hidden">{children}</main>
      </SidebarInset>
      <AssistantDock />
    </SidebarProvider>
  )
}

function TopBanner() {
  const { error } = useConnection()
  return error ? <ConnectionBanner className="mx-4 mt-3 w-auto" /> : null
}

/** In the top bar, only on the sandbox (memoryd dev), and not while the demo runs. */
function StartDemoButton() {
  const demo = useAppState((s) => !!s.status?.demo)
  const { open } = useTour()
  if (!demo || open) return null
  return (
    <Button size="sm" onClick={tour.start} className="gap-1.5">
      <Play className="size-3.5" /> Guided demo
    </Button>
  )
}

function TopStatus() {
  const now = useNow(10_000)
  const { error } = useConnection()
  const tone = useAppState((s) => statusTone(s.status, s.error))
  const text = useAppState((s) => statusText(s.status, s.error))
  const captureDown = useAppState((s) => (s.status && !s.status.capture.ok ? (s.status.capture.error ?? "") : null))
  const moments = useAppState((s) => s.status?.index.moments)
  const lastIngest = useAppState((s) => s.status?.index.last_ingest ?? null)
  return (
    <div data-tour="status" className="hidden items-center gap-3 text-xs md:flex">
      {captureDown !== null && !error && (
        <span className="inline-flex items-center gap-1 text-warn-fg" title={captureDown}>
          <CircleAlert className="size-3.5" aria-hidden /> Capture service unreachable
        </span>
      )}
      <span className="inline-flex items-center gap-2">
        <StatusDot tone={tone} pulse={tone === "ok"} />
        <span className="font-medium">{text}</span>
        {moments != null && !error && (
          <span className="text-muted-foreground tabular">
            {fmtNumber(moments)} moments · last ingest {fmtAgo(lastIngest, now)}
          </span>
        )}
      </span>
      <LiveBadge />
    </div>
  )
}

function DaemonCard() {
  const { error, online } = useConnection()
  const tone = useAppState((s) => statusTone(s.status, s.error))
  const policy = useAppState((s) => (s.status ? `v${s.status.policy.version} · ${s.status.policy.sha256.slice(0, 7)}` : null))
  const captureOk = useAppState((s) => s.status?.capture.ok ?? true)
  // CPU and memory figures move on every poll; round them so this card redraws only when what it shows changes.
  const capture = useAppState((s) => {
    const r = s.status?.resources.capture
    return r ? `${r.cpu_pct.toFixed(1)}% CPU · ${Math.round(r.rss_mb)} MB` : null
  })
  const memoryd = useAppState((s) => {
    const r = s.status?.resources.memoryd
    return r ? `${r.cpu_pct.toFixed(1)}% CPU · ${Math.round(r.rss_mb)} MB` : null
  })
  const excluded = useAppState((s) => s.status?.index.excluded_total ?? 0)
  return (
    <div data-tour="daemon" className="rounded-lg border bg-card p-2.5 text-xs shadow-xs group-data-[collapsible=icon]:hidden">
      <div className="flex items-center gap-2">
        <StatusDot tone={tone} />
        <span className="font-medium">memoryd</span>
        <span className="ml-auto font-mono text-muted-foreground">127.0.0.1</span>
      </div>
      {online ? (
        <dl className="mt-1.5 space-y-0.5 text-muted-foreground">
          <Row k="Policy" v={policy} />
          <Row k="Capture" v={<span className={cn(!captureOk && "text-warn-fg")}>{captureOk ? (capture ?? "ok") : "unreachable"}</span>} />
          {memoryd && <Row k="memoryd" v={memoryd} />}
          <Row k="Excluded" v={`${fmtNumber(excluded)} never stored`} />
        </dl>
      ) : (
        <p className="mt-1 text-muted-foreground">{error ? "Not connected" : "Connecting…"}</p>
      )}
    </div>
  )
}

function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <dt>{k}</dt>
      <dd className="truncate text-right font-mono text-foreground/80 tabular">{v}</dd>
    </div>
  )
}
