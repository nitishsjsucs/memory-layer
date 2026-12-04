// The assistant panel, docked on the right of every screen. Opened from the top bar's button or with ⌘J / Ctrl+J;
// Escape closes it and returns focus to the button. Its width (340–560 px) is remembered on this Mac.
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react"
import { ArrowLeft, Ellipsis, History, MessageSquarePlus, Sparkles, X } from "lucide-react"
import { assistantApi, type AssistantStatus } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { useAsync } from "@/lib/hooks"
import { useLiveState } from "@/lib/live"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingBlock } from "@/components/states"
import { ChatList } from "./chats"
import { Conversation } from "./conversation"
import { Disclosure } from "./disclosure"
import { useOpenPage } from "./page"
import { clampWidth, MAX_WIDTH, MIN_WIDTH, panel, usePanel } from "./store"

const PANEL_ID = "assistant-panel"
const TOGGLE_ID = "assistant-toggle"
const STEP = 20

function closeAndRefocus() {
  const inside = document.getElementById(PANEL_ID)?.contains(document.activeElement)
  panel.close()
  if (inside) document.getElementById(TOGGLE_ID)?.focus()
}

/** In the top bar. `labelClassName` hides the word in a narrow bar (it stays the button's name). */
export function AssistantButton({ labelClassName }: { labelClassName?: string }) {
  const { open } = usePanel()
  return (
    <Button
      id={TOGGLE_ID}
      size="sm"
      variant={open ? "secondary" : "ghost"}
      className="gap-1.5"
      aria-expanded={open}
      aria-controls={open ? PANEL_ID : undefined}
      aria-keyshortcuts="Meta+J Control+J"
      title="Assistant (⌘J)"
      onClick={() => (open ? closeAndRefocus() : panel.open())}
    >
      <Sparkles className="size-3.5" aria-hidden /> <span className={labelClassName}>Assistant</span>
    </Button>
  )
}

/** Beside the screen. Always mounted, so the shortcut works while it is closed. */
export function AssistantDock() {
  const p = usePanel()
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key.toLowerCase() !== "j" || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return
      e.preventDefault()
      if (document.getElementById(PANEL_ID)) closeAndRefocus()
      else panel.open()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])
  if (!p.open) return null
  return <Dock />
}

function Dock() {
  const p = usePanel()
  const { online } = useConnection()
  const live = useLiveState()
  const status = useAsync(() => assistantApi.assistant(), [], {
    enabled: online,
    refreshOn: ["assistant", "routine", "pause", "policy"],
    intervalMs: live === "live" ? 30_000 : 3_000,
  })
  const [disclosure, setDisclosure] = useState(false)
  const s = status.data

  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== "Escape" || e.defaultPrevented) return
    if (document.querySelector("[role=dialog],[role=alertdialog],[role=menu],[role=listbox]")) return
    e.preventDefault()
    closeAndRefocus()
  }

  return (
    <aside
      id={PANEL_ID}
      data-tour="assistant-panel"
      aria-labelledby="assistant-title"
      onKeyDown={onKeyDown}
      style={{ width: p.width, maxWidth: "100vw" }}
      className="fixed inset-y-0 right-0 z-40 flex shrink-0 flex-col border-l bg-background shadow-lg md:relative md:inset-auto md:z-auto md:my-2 md:mr-2 md:rounded-xl md:border md:shadow-sm"
    >
      <Resizer width={p.width} />
      <header className="flex h-12 shrink-0 items-center gap-1 border-b px-2">
        {p.list ? (
          <Button size="icon-sm" variant="ghost" aria-label="Back to the conversation" onClick={() => panel.showList(false)}>
            <ArrowLeft />
          </Button>
        ) : (
          <Button size="icon-sm" variant="ghost" aria-label="Conversations" title="Conversations" onClick={() => panel.showList(true)} disabled={!s?.on}>
            <History />
          </Button>
        )}
        <h2 id="assistant-title" className="truncate text-[13px] font-semibold">
          {p.list ? "Conversations" : "Assistant"}
        </h2>
        <div className="ml-auto flex items-center">
          <Button
            size="icon-sm"
            variant="ghost"
            aria-label="New conversation"
            title="New conversation"
            disabled={!s?.on}
            onClick={() => {
              setDisclosure(false)
              panel.show(null)
            }}
          >
            <MessageSquarePlus />
          </Button>
          {s?.loaded && <Menu status={s} onChanged={status.reload} onDisclosure={() => setDisclosure(true)} />}
          <Button size="icon-sm" variant="ghost" aria-label="Close the assistant" title="Close (Esc, ⌘J)" onClick={closeAndRefocus}>
            <X />
          </Button>
        </div>
      </header>
      <div className="min-h-0 flex-1">
        {!s ? (
          status.error ? (
            <ErrorBlock title="Your assistant is not reachable" error={status.error} onRetry={status.reload} />
          ) : (
            <LoadingBlock label={online ? "Loading your assistant…" : "Waiting for memoryd…"} />
          )
        ) : !s.loaded ? (
          <ErrorBlock title="Your assistant could not be loaded" error={s.why_not} onRetry={status.reload} />
        ) : !s.on || disclosure ? (
          <Disclosure status={s} onChanged={status.reload} onClose={s.on ? () => setDisclosure(false) : undefined} />
        ) : p.list ? (
          <ChatList current={p.chatId} />
        ) : (
          <Body status={s} chatId={p.chatId} focus={p.focus} onChanged={status.reload} />
        )}
      </div>
    </aside>
  )
}

function Body({ status, chatId, focus, onChanged }: { status: AssistantStatus; chatId: string | null; focus: number; onChanged: () => void }) {
  const open = useOpenPage()
  return <Conversation key={chatId ?? "new"} status={status} chatId={chatId} open={open} focus={focus} onChanged={onChanged} />
}

function Menu({ status, onChanged, onDisclosure }: { status: AssistantStatus; onChanged: () => void; onDisclosure: () => void }) {
  const { online } = useConnection()
  const [confirmAll, setConfirmAll] = useState(false)
  const set = (body: { on?: boolean; model?: string }) => void runAction(() => assistantApi.setAssistant(body)).then(onChanged)
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button size="icon-sm" variant="ghost" aria-label="Assistant settings" title="Settings" disabled={!online}>
            <Ellipsis />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-60">
          <DropdownMenuLabel className="text-xs text-muted-foreground">Model</DropdownMenuLabel>
          <DropdownMenuRadioGroup value={status.model} onValueChange={(m) => set({ model: m })}>
            {Object.entries(status.models ?? {}).map(([id, name]) => (
              <DropdownMenuRadioItem key={id} value={id}>
                {name}
                {id === status.default_model ? " (default)" : ""}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
          <DropdownMenuSeparator />
          <DropdownMenuItem onSelect={onDisclosure}>What it sends where</DropdownMenuItem>
          {status.on && <DropdownMenuItem onSelect={() => set({ on: false })}>Switch off</DropdownMenuItem>}
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onSelect={() => setConfirmAll(true)}>
            Delete all conversations…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <ConfirmDialog
        open={confirmAll}
        onOpenChange={setConfirmAll}
        title="Delete every conversation?"
        confirmLabel="Delete all"
        destructive
        onConfirm={() => {
          setConfirmAll(false)
          void runAction(() => assistantApi.deleteAssistantChats(), "Deleted every conversation").then((r) => r && panel.show(null))
        }}
      >
        <p>
          Every conversation is deleted from this Mac: the questions, the answers and any proposal not yet applied. An
          answer being written is stopped first. This cannot be undone.
        </p>
        <p>The receipts of what they read stay in your receipt log; they hold no text.</p>
      </ConfirmDialog>
    </>
  )
}

/** The panel's left edge: drag it, or focus it and use the arrow keys (Home and End for the narrowest and widest). */
function Resizer({ width }: { width: number }) {
  const drag = useRef<{ x: number; w: number } | null>(null)
  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    e.currentTarget.setPointerCapture(e.pointerId)
    drag.current = { x: e.clientX, w: width }
  }
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (d) panel.setWidth(d.w + (d.x - e.clientX))
  }
  const end = () => {
    drag.current = null
  }
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const next =
      e.key === "ArrowLeft" ? width + STEP : e.key === "ArrowRight" ? width - STEP : e.key === "Home" ? MIN_WIDTH : e.key === "End" ? MAX_WIDTH : null
    if (next === null) return
    e.preventDefault()
    panel.setWidth(clampWidth(next))
  }
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the assistant panel"
      aria-valuemin={MIN_WIDTH}
      aria-valuemax={MAX_WIDTH}
      aria-valuenow={width}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={end}
      onPointerCancel={end}
      onKeyDown={onKeyDown}
      className="absolute inset-y-0 -left-1 z-10 hidden w-2 cursor-col-resize touch-none rounded-full outline-none hover:bg-ring/30 focus-visible:bg-ring/50 md:block"
    />
  )
}
