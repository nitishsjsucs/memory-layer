// The owner's conversations with the assistant: open one, delete one, or delete them all.
import { useState } from "react"
import { MessagesSquare, Trash2 } from "lucide-react"
import { assistantApi, type AssistantChatSummary } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtAgo } from "@/lib/format"
import { useAsync, useNow } from "@/lib/hooks"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { EmptyState, Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingRows } from "@/components/states"
import { panel } from "./store"

export function ChatList({ current }: { current: string | null }) {
  const { online } = useConnection()
  const now = useNow(30_000)
  const chats = useAsync(() => assistantApi.assistantChats().then((d) => d.chats), [], {
    enabled: online,
    refreshOn: ["assistant", "forget"],
  })
  const [doomed, setDoomed] = useState<AssistantChatSummary | "all" | null>(null)

  async function remove(which: AssistantChatSummary | "all") {
    const r = await runAction<unknown>(
      () => (which === "all" ? assistantApi.deleteAssistantChats() : assistantApi.deleteAssistantChat(which.id)),
      which === "all" ? "Deleted every conversation" : "Conversation deleted",
    )
    if (r && (which === "all" || which.id === current)) panel.show(null)
    else if (r) panel.showList(true)
    chats.reload()
  }

  if (!chats.data) {
    return chats.error ? (
      <ErrorBlock title="Conversations could not be loaded" error={chats.error} onRetry={chats.reload} />
    ) : (
      <LoadingRows rows={4} label="Loading conversations" />
    )
  }
  const list = chats.data
  return (
    <div className="flex h-full min-h-0 flex-col">
      {list.length === 0 ? (
        <EmptyState
          icon={MessagesSquare}
          title="No conversations yet"
          className="flex-1"
          action={
            <Button size="sm" variant="outline" onClick={() => panel.show(null)}>
              Ask a question
            </Button>
          }
        >
          <p>Questions you ask your assistant are kept here, on this Mac.</p>
        </EmptyState>
      ) : (
        <ul aria-label="Conversations" className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
          {list.map((c) => (
            <li key={c.id} className="group flex items-center gap-1">
              <button
                type="button"
                aria-current={c.id === current ? "true" : undefined}
                onClick={() => panel.show(c.id)}
                className={cn(
                  "min-w-0 flex-1 rounded-md px-2.5 py-1.5 text-left hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none",
                  c.id === current && "bg-accent",
                )}
              >
                <span className="block truncate text-[13px] font-medium">{c.title}</span>
                <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  {c.mode === "feedback" && <span>Feedback ·</span>}
                  <span>
                    {c.turns} {c.turns === 1 ? "question" : "questions"} · {fmtAgo(c.updated_at, now)}
                  </span>
                  {c.running && (
                    <Pill tone="ok" dot className="h-4 px-1.5">
                      Answering
                    </Pill>
                  )}
                </span>
              </button>
              <Button
                size="icon-xs"
                variant="ghost"
                aria-label={`Delete conversation: ${c.title}`}
                disabled={!online}
                className="opacity-60 group-hover:opacity-100 focus-visible:opacity-100"
                onClick={() => setDoomed(c)}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {list.length > 0 && (
        <div className="border-t p-2">
          <Button size="xs" variant="ghost" className="text-bad-fg" disabled={!online} onClick={() => setDoomed("all")}>
            <Trash2 /> Delete all conversations
          </Button>
        </div>
      )}
      <ConfirmDialog
        open={doomed !== null}
        onOpenChange={(o) => !o && setDoomed(null)}
        title={doomed === "all" ? "Delete every conversation?" : "Delete this conversation?"}
        confirmLabel={doomed === "all" ? "Delete all" : "Delete"}
        destructive
        onConfirm={() => {
          const d = doomed
          setDoomed(null)
          if (d) void remove(d)
        }}
      >
        <p>
          {doomed === "all" ? "Every conversation is" : "It is"} deleted from this Mac: the questions, the answers and any
          proposal not yet applied. An answer being written is stopped first. This cannot be undone.
        </p>
        <p>The receipts of what it read stay in your receipt log; they hold no text.</p>
      </ConfirmDialog>
    </div>
  )
}
