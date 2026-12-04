// What the assistant sends where, shown before it can be switched on (and again from the panel's menu). Switching on
// sends back the version of this text the owner read; memoryd refuses an older one.
import { useState, type ReactNode } from "react"
import { Sparkles } from "lucide-react"
import { assistantApi, toApiError, type AssistantStatus } from "@/lib/api"
import { errorText, useConnection } from "@/lib/app-data"
import { fmtNumber } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { PathText } from "@/components/path"

export function Disclosure({
  status,
  onChanged,
  onClose,
}: {
  status: AssistantStatus
  onChanged: () => void
  /** When it is already on: back to the conversation. */
  onClose?: () => void
}) {
  const { online } = useConnection()
  const d = status.disclosure
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  if (!d) return null

  async function change(body: { on?: boolean; model?: string }) {
    setBusy(true)
    setError(null)
    try {
      await assistantApi.setAssistant(body.on ? { ...body, disclosure: d!.version } : body)
      onChanged()
      if (body.on) onClose?.()
    } catch (e) {
      setError(errorText(toApiError(e)))
    } finally {
      setBusy(false)
    }
  }

  const models = Object.entries(status.models ?? {})
  return (
    <div className="h-full overflow-y-auto px-4 py-4">
      <div className="mb-3 flex items-center gap-2">
        <span className="grid size-8 place-items-center rounded-full border bg-muted/60">
          <Sparkles className="size-4 text-muted-foreground" aria-hidden />
        </span>
        <h3 className="text-[13px] font-semibold">{status.on ? "What your assistant sends where" : "Before you switch on your assistant"}</h3>
      </div>
      <p className="mb-3 text-[13px] text-muted-foreground">
        Ask about your own memory and workflows, on any screen. It answers only you, and it is off until you switch it on.
      </p>
      <dl className="space-y-3 text-[13px]">
        <Item term="Where it runs">
          Each question starts Claude Code on this Mac with {d.model}. Claude Code sends what is below to Anthropic to write
          the answer, under your own Claude Code sign-in. One question runs at a time, for at most {Math.round(d.timeout_s / 60)} minutes.
        </Item>
        <Item term="What each question sends">
          Your question, the last {d.history} messages of the conversation, and the page you have open: Memory Layer builds
          it from your memory, not from the screen, up to {fmtNumber(d.page_chars)} characters. All of it is masked like
          any release to an agent.
        </Item>
        <Item term="What it may read while answering">
          Your memory, through the tools outside agents use, and only within this access:
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
            {d.scope.map((l) => (
              <li key={l}>{l}</li>
            ))}
          </ul>
          {d.sees_unreviewed && (
            <p className="mt-1">
              It also sees workflows you have not reviewed yet, marked as not reviewed, so it can help you review them.
              Outside agents still get reviewed workflows only.
            </p>
          )}
          <p className="mt-1">Every read writes a receipt; each answer links to the receipts it made.</p>
        </Item>
        <Item term="What it can change">
          Nothing by itself. When you give feedback on a workflow it may propose one thing to remember and small edits to
          the workflow's words. The workflow changes only if you press Apply.
        </Item>
        <Item term="What is kept">
          Conversations stay on this Mac, in <PathText path={d.store} />. Forget, a new
          exclusion and your retention setting remove every answer that used memory that is gone. Screenshots are never
          sent or kept.
        </Item>
        <Item term="When it cannot answer">
          It shares one slot with Memory Layer's other routines. While one of them runs, your question is not sent; ask
          again when it has finished. It also stops while memory is paused.
        </Item>
      </dl>

      {models.length > 0 && (
        <label className="mt-4 block space-y-1 text-xs text-muted-foreground">
          Model
          <Select value={status.model} onValueChange={(m) => void change({ model: m })} disabled={busy || !online}>
            <SelectTrigger size="sm" className="w-full text-foreground" aria-label="Model your assistant uses">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {models.map(([id, name]) => (
                <SelectItem key={id} value={id}>
                  {name}
                  {id === status.default_model ? " (default)" : ""}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>
      )}

      {error && (
        <p role="alert" className="mt-3 text-xs text-bad-fg">
          {error}
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-2">
        {status.on ? (
          <>
            <Button size="sm" onClick={onClose}>
              Back to the conversation
            </Button>
            <Button size="sm" variant="outline" disabled={busy || !online} onClick={() => void change({ on: false })}>
              Switch off
            </Button>
          </>
        ) : (
          <Button size="sm" disabled={busy || !online} onClick={() => void change({ on: true })}>
            <Sparkles /> I've read this. Switch on
          </Button>
        )}
      </div>
      <p className="mt-2 text-xs text-muted-foreground">
        Switching off ends its access at once, including an answer being written.
      </p>
    </div>
  )
}

function Item({ term, children }: { term: string; children: ReactNode }) {
  return (
    <div>
      <dt className="font-medium">{term}</dt>
      <dd className="text-muted-foreground [&_p]:text-muted-foreground">{children}</dd>
    </div>
  )
}
