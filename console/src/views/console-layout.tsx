import type { ReactNode } from "react"
import { CircleAlert, Play, Radio, RefreshCw } from "lucide-react"
import { useAppState, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtNumber } from "@/lib/format"
import { navigate, useNow } from "@/lib/hooks"
import { useLiveState } from "@/lib/live"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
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
import { ConnectionBanner, ForgetControl, LIVE_TEXT, PauseControl, PolicyBanner, statusText, statusTone } from "@/components/status"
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

      <SidebarInset className="min-h-0 min-w-0 overflow-hidden">
        {/* One line at every width: the top bar is its own container, and what it holds collapses in order (the
            breadcrumb's "Memory Layer", then button labels, then the status text) as it narrows. The moments count,
            last ingest and live state sit in the status button's popover. */}
        <header className="@container/top flex h-12 shrink-0 items-center gap-2 border-b px-3 whitespace-nowrap">
          <SidebarTrigger className="-ml-0.5" />
          <Separator orientation="vertical" className="mx-1 hidden data-[orientation=vertical]:h-4 @md/top:block" />
          <div className="flex min-w-0 items-center gap-1.5 text-[13px]">
            <span className="hidden text-muted-foreground @3xl/top:inline">Memory Layer</span>
            <span className="hidden text-muted-foreground/60 @3xl/top:inline" aria-hidden>
              /
            </span>
            <span className="truncate font-medium">{screen.label}</span>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-1.5 @2xl/top:gap-2">
            <TopStatus />
            <StartDemoButton />
            <span data-tour="forget">
              <ForgetControl labelClassName="sr-only @3xl/top:not-sr-only" />
            </span>
            <span data-tour="pause">
              <PauseControl labelClassName="sr-only @3xl/top:not-sr-only" showResume={false} />
            </span>
            <AssistantButton labelClassName="sr-only @xl/top:not-sr-only" />
          </div>
        </header>
        <TopBanner />
        <main id="main" className="@container/main min-h-0 flex-1 overflow-hidden">
          {children}
        </main>
      </SidebarInset>
      <AssistantDock />
    </SidebarProvider>
  )
}

/** Above every screen: memoryd unreachable, or else its policy file invalid (which renders nothing while it is valid). */
function TopBanner() {
  const { error } = useConnection()
  return error ? <ConnectionBanner className="mx-4 mt-3 w-auto" /> : <PolicyBanner className="mx-4 mt-3 w-auto" />
}

/** In the top bar, only on the sandbox (memoryd dev), and not while the demo runs. */
function StartDemoButton() {
  const demo = useAppState((s) => !!s.status?.demo)
  const { open } = useTour()
  if (!demo || open) return null
  return (
    <Button size="sm" onClick={tour.start} className="gap-1.5" title="Guided demo">
      <Play className="size-3.5" aria-hidden /> <span className="sr-only @2xl/top:not-sr-only">Guided demo</span>
    </Button>
  )
}

/**
 * The status, as one button: a dot and a word in the bar, the details (moments, last ingest, live updates, the
 * capture service) in its popover, so the bar stays one line however narrow the window is.
 */
function TopStatus() {
  const now = useNow(10_000)
  const { error } = useConnection()
  const live = useLiveState()
  const tone = useAppState((s) => statusTone(s.status, s.error))
  const text = useAppState((s) => statusText(s.status, s.error))
  const captureDown = useAppState((s) => (s.status && !s.status.capture.ok ? (s.status.capture.error ?? "") : null))
  const moments = useAppState((s) => s.status?.index.moments)
  const lastIngest = useAppState((s) => s.status?.index.last_ingest ?? null)
  const LiveIcon = live === "live" ? Radio : RefreshCw
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button data-tour="status" variant="ghost" size="sm" className="gap-1.5 px-2 text-xs has-[>svg]:px-2">
          <StatusDot tone={tone} pulse={tone === "ok"} />
          <span className="sr-only font-medium @lg/top:not-sr-only">{text}</span>
          {captureDown !== null && !error && (
            <>
              <CircleAlert className="size-3.5 text-warn-fg" aria-hidden />
              <span className="sr-only">, capture service unreachable</span>
            </>
          )}
          {!error && (
            <>
              <LiveIcon className={cn("size-3.5", live === "down" ? "text-warn-fg" : "text-muted-foreground")} aria-hidden />
              <span className="sr-only">, {LIVE_TEXT[live].text}</span>
            </>
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72 space-y-2 p-3 text-xs">
        <p className="flex items-center gap-2 text-[13px] font-medium">
          <StatusDot tone={tone} /> {text}
        </p>
        {error ? (
          <p className="text-muted-foreground">The connection banner says what is wrong; the console retries every few seconds.</p>
        ) : (
          <dl className="space-y-1">
            <Row k="Moments in memory" v={moments != null ? fmtNumber(moments) : "…"} plain />
            <Row k="Last ingest" v={fmtAgo(lastIngest, now)} plain />
            <Row k="Updates" v={<span className={cn(live === "down" && "text-warn-fg")}>{LIVE_TEXT[live].text}</span>} plain />
            {captureDown !== null && (
              <Row k="Capture service" v={<span className="text-warn-fg">unreachable</span>} plain />
            )}
          </dl>
        )}
        {!error && <p className="text-muted-foreground">{LIVE_TEXT[live].title}.</p>}
        {captureDown && !error && <p className="break-words text-warn-fg">{captureDown}</p>}
      </PopoverContent>
    </Popover>
  )
}

function DaemonCard() {
  const { error, online } = useConnection()
  const tone = useAppState((s) => statusTone(s.status, s.error))
  const policy = useAppState((s) => {
    const p = s.status?.policy
    if (!p) return null
    return p.valid ? `v${p.version} · ${(p.sha256 ?? "").slice(0, 7)}` : "error · locked"
  })
  const policyOk = useAppState((s) => s.status?.policy.valid ?? true)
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
          <Row k="Policy" v={<span className={cn(!policyOk && "text-bad-fg")}>{policy}</span>} />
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

function Row({ k, v, plain }: { k: string; v: ReactNode; plain?: boolean }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <dt className={cn(plain && "text-muted-foreground")}>{k}</dt>
      <dd className={cn("truncate text-right text-foreground/80 tabular", !plain && "font-mono")}>{v}</dd>
    </div>
  )
}
