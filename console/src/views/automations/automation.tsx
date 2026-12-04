// One approved automation: its switch and schedule, its last result readable in place, what it cost, its receipts and
// access, a test run, edits (prompt, fewer tools, model) and Delete.
import { useState } from "react"
import { ChevronDown, ChevronRight, CircleAlert, Film, Loader2, Pencil, Play, ReceiptText, ShieldCheck, Trash2 } from "lucide-react"
import { api, sampleRunLabel, type Automation, type AutomationResult, type AutomationsStatus } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtIn, fmtWhen } from "@/lib/format"
import { href, useAsync, useNow } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingBlock } from "@/components/states"
import { costText, HEALTH, ModelPicker, RESULT_STATE, SchedulePicker, ScopeList, scheduleLabel, ToolsPicker, usd } from "./shared"

export function AutomationCard({ a, status }: { a: Automation; status: AutomationsStatus }) {
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const now = useNow(30_000)
  const [editing, setEditing] = useState(false)
  const [details, setDetails] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const id = `auto-${a.id}`
  const running = a.state === "running"
  const health = HEALTH[a.health] ?? HEALTH.new
  const off = !online || !a.loaded
  const ended = a.access_ended ?? null // the owner ended its access on Agents: memoryd switched it off and keeps it off
  const testLabel = sampleRunLabel(status.samples?.test)

  const act = async (fn: () => Promise<unknown>, done?: string) => {
    await runAction(fn, done)
    invalidate("routine")
  }

  return (
    <article aria-labelledby={`${id}-title`} className="rounded-xl border bg-card p-4 shadow-xs">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id={`${id}-title`} className="text-[15px] font-semibold">
          {a.title}
        </h3>
        <Pill tone={health.tone} dot title={health.help}>
          {health.label}
        </Pill>
        {running && (
          <Pill tone="outline">
            <Loader2 className="size-3 animate-spin" aria-hidden /> Running
          </Pill>
        )}
        <span className="flex-1" />
        <label htmlFor={`${id}-on`} className="text-xs text-muted-foreground">
          {a.on ? "On" : ended ? "Off: access ended" : "Off"}
        </label>
        <Switch
          id={`${id}-on`}
          checked={a.on}
          disabled={off || (!!ended && !a.on)}
          aria-label={`Run ${a.title} on its schedule`}
          onCheckedChange={(v) => void act(() => api.switchAutomation(a.id, v), v ? "Switched on" : "Switched off")}
        />
      </div>
      <p className="mt-1 text-[12.5px] text-muted-foreground">{a.does}</p>

      {a.refused && (
        <p role="alert" className="mt-2 flex items-start gap-1.5 text-xs text-bad-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> memoryd could not load its file: {a.refused}
        </p>
      )}
      {ended && (
        <p role="status" className="mt-2 flex items-start gap-1.5 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
          <span>
            Switched off: you ended its access on{" "}
            <a href={href("/agents", { view: "requests", request: ended.consent_id })} className="item-link font-medium underline">
              Agents
            </a>{" "}
            {fmtAgo(ended.at)}, so every read it tried would be refused. An ended access is not given back: delete it, and let the
            automation finder propose it again if you want it back.
          </span>
        </p>
      )}
      {a.text_removed && (
        <p className="mt-2 flex items-start gap-1.5 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
          <span>
            memoryd removed text that repeated a detail no longer in your memory and switched it off. Read its prompt under{" "}
            <button type="button" className="item-link font-medium underline" aria-expanded={details} onClick={() => setDetails(true)}>
              Details
            </button>{" "}
            before you switch it on again.
          </span>
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 text-[12.5px]">
        <span className="flex items-center gap-2">
          <span className="text-muted-foreground">Schedule</span>
          <SchedulePicker
            value={a.schedule}
            disabled={off}
            label={`Schedule for ${a.title}`}
            onChange={(v) => void act(() => api.editAutomation(a.id, { schedule: v }))}
          />
        </span>
        <span className="text-muted-foreground">
          {!a.on
            ? "Off: runs only when you test it"
            : a.schedule === "manual"
              ? "On, with no schedule: set one to run it"
              : a.next_due
                ? `Next run ${fmtIn(a.next_due, now)}`
                : scheduleLabel(a.schedule)}
        </span>
        <span>
          <span className="text-muted-foreground">Cost so far </span>
          {a.cost_total.runs ? `${usd(a.cost_total.usd)} over ${a.cost_total.runs} run${a.cost_total.runs === 1 ? "" : "s"}` : "no runs yet"}
        </span>
        <a className="item-link flex items-center gap-1" href={href("/receipts", { agent: a.client_id })}>
          <ReceiptText className="size-3.5" aria-hidden /> Its receipts
        </a>
      </div>

      <LastResult r={a.last_result} title={a.title} />

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button size="sm" variant="outline" disabled={off || running || !!ended} onClick={() => void act(() => api.testRunAutomation(a.id), "Test run started")}>
          {running ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} Test run
        </Button>
        {demo && (
          <Button
            size="sm"
            variant="outline"
            disabled={off || running || !!ended}
            title={`Replays a ${testLabel}${status.samples?.test?.made === "recorded" ? "" : " (written by hand)"} through this automation's own token and tools: same gate and checks, no model`}
            onClick={() => void act(() => api.demoRunAutomation(a.id, 0.3), `Replay of the ${testLabel} started`)}
          >
            <Film aria-hidden /> Replay {testLabel === "recorded run" ? "recorded" : "sample"} test run
          </Button>
        )}
        <Button size="sm" variant="outline" disabled={off} aria-expanded={editing} onClick={() => setEditing((v) => !v)}>
          <Pencil aria-hidden /> Edit
        </Button>
        <Button size="sm" variant="ghost" aria-expanded={details} onClick={() => setDetails((v) => !v)}>
          {details ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} Details
        </Button>
        <span className="flex-1" />
        <Button size="sm" variant="ghost" className="text-bad-fg" disabled={!online} onClick={() => setDeleting(true)}>
          <Trash2 aria-hidden /> Delete
        </Button>
      </div>

      {editing && <EditForm a={a} status={status} onDone={() => setEditing(false)} />}
      {details && <Details a={a} />}

      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete ${a.title}?`}
        confirmLabel="Delete"
        destructive
        onConfirm={() => {
          setDeleting(false)
          void act(() => api.deleteAutomation(a.id), "Deleted")
        }}
      >
        <p>
          This stops it if it is running, deletes its file and every result it kept, removes its agent id and ends its access. Its receipts
          stay in the record, as every receipt does. This can't be undone; the finder can propose it again later.
        </p>
      </ConfirmDialog>
    </article>
  )
}

/** The last result, readable in place. The text is the model's: shown as plain text, never as markup. */
function LastResult({ r, title }: { r: AutomationResult | null; title: string }) {
  if (!r) {
    return (
      <p className="mt-3 rounded-lg border border-dashed px-3 py-2 text-xs text-muted-foreground">
        No result yet. A test run shows what it hands back.
      </p>
    )
  }
  return (
    <section aria-label={`Last result of ${title}`} className="mt-3 rounded-lg border bg-background/60">
      <ResultHead r={r} />
      <ResultBody r={r} />
    </section>
  )
}

function ResultHead({ r }: { r: AutomationResult }) {
  const st = RESULT_STATE[r.state] ?? { label: r.state, tone: "muted" as const }
  const cost = costText(r.cost)
  return (
    <div className="flex flex-wrap items-center gap-2 border-b px-3 py-1.5 text-xs text-muted-foreground">
      <Pill tone={r.empty ? "warn" : st.tone} dot>
        {r.empty ? "Empty" : st.label}
      </Pill>
      <span>
        {r.trigger === "test" ? "Test run" : r.trigger === "schedule" ? "On schedule" : r.trigger} · {fmtWhen(r.finished_at)}
      </span>
      <span>· read {r.moments_read} moment{r.moments_read === 1 ? "" : "s"}</span>
      {r.denied > 0 && <span className="text-warn-fg">· {r.denied} read{r.denied === 1 ? "" : "s"} refused</span>}
      {cost && <span>· {cost}</span>}
      <span className="flex-1" />
      {r.receipts.length > 0 && (
        <a className="item-link" href={href("/receipts", { seq: String(r.receipts[r.receipts.length - 1]) })}>
          {r.receipts.length} receipt{r.receipts.length === 1 ? "" : "s"}
        </a>
      )}
    </div>
  )
}

function ResultBody({ r }: { r: AutomationResult }) {
  return (
    <div className="px-3 py-2">
      {r.text ? (
        <pre className="max-h-[320px] overflow-auto font-sans text-[12.5px] leading-relaxed whitespace-pre-wrap">{r.text}</pre>
      ) : (
        <p className="text-xs text-muted-foreground">
          {r.state === "finished" ? "It handed back nothing." : "No result: the run did not finish. Details shows its runs and errors."}
        </p>
      )}
      {r.text_removed && (
        <p className="mt-1 text-xs text-warn-fg">memoryd removed text that repeated a detail no longer in your memory.</p>
      )}
    </div>
  )
}

function EditForm({ a, status, onDone }: { a: Automation; status: AutomationsStatus; onDone: () => void }) {
  const { online } = useConnection()
  const full = useAsync(() => api.automation(a.id), [a.id], { enabled: online })
  const [prompt, setPrompt] = useState<string | null>(null)
  const [tools, setTools] = useState(a.tools)
  const [busy, setBusy] = useState(false)
  const id = `auto-${a.id}-edit`
  if (!full.data) {
    return full.error ? (
      <ErrorBlock title="Couldn't load its prompt" error={full.error} onRetry={full.reload} />
    ) : (
      <LoadingBlock label="Loading its prompt…" />
    )
  }
  const current = full.data.prompt ?? ""
  const text = prompt ?? current
  const save = async () => {
    setBusy(true)
    const r = await runAction(
      () => api.editAutomation(a.id, { ...(text !== current ? { prompt: text } : {}), ...(tools.join() !== a.tools.join() ? { tools } : {}) }),
      "Saved",
    )
    setBusy(false)
    invalidate("routine")
    if (r) onDone()
  }
  return (
    <form
      className="mt-3 grid grid-cols-1 gap-4 rounded-lg border bg-background/60 p-3 @3xl/main:grid-cols-[1fr_240px]"
      onSubmit={(e) => {
        e.preventDefault()
        void save()
      }}
    >
      <div className="min-w-0 space-y-1">
        <label htmlFor={`${id}-prompt`} className="text-xs font-medium text-muted-foreground">
          Its prompt
        </label>
        <Textarea id={`${id}-prompt`} value={text} onChange={(e) => setPrompt(e.target.value)} rows={10} className="font-mono text-xs" />
        <p className="text-xs text-muted-foreground">Your words: memoryd keeps them as you write them and keeps its own rules above them.</p>
      </div>
      <div className="space-y-3">
        <ToolsPicker within={a.tools} value={tools} onChange={setTools} allowed={status.allowed_tools} disabled={!online} idPrefix={id} />
        <p className="text-xs text-muted-foreground">A tool it was not approved for needs a new proposal.</p>
        <div>
          <div id={`${id}-model`} className="text-xs font-medium text-muted-foreground">
            Model
          </div>
          <ModelPicker
            value={a.model ?? status.default_model}
            onChange={(m) => void runAction(() => api.editAutomation(a.id, { model: m })).then(() => invalidate("routine"))}
            models={status.models}
            disabled={!online}
            labelledBy={`${id}-model`}
          />
        </div>
        <div className="flex gap-2">
          <Button size="sm" type="submit" disabled={!online || busy || (text === current && tools.join() === a.tools.join())}>
            Save
          </Button>
          <Button size="sm" type="button" variant="ghost" onClick={onDone}>
            Cancel
          </Button>
        </div>
      </div>
    </form>
  )
}

/** Its access, its file as written, and every result it kept. */
function Details({ a }: { a: Automation }) {
  const { online } = useConnection()
  const full = useAsync(() => api.automation(a.id), [a.id], { enabled: online, refreshOn: ["routine", "forget", "consent"] })
  const [showFile, setShowFile] = useState(false)
  const d = full.data
  return (
    <div className="mt-3 space-y-3 rounded-lg border bg-background/60 p-3 text-[12.5px]">
      <section aria-label="Its access">
        <p className="flex items-start gap-2 font-medium">
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-ok-fg" aria-hidden /> {a.can_do}
        </p>
        {a.access ? (
          <>
            <p className="mt-2 text-xs text-muted-foreground">
              It reads as <code className="font-mono">{a.client_id}</code> ({a.name ?? a.id}) under your approval{" "}
              <a className="item-link" href={href("/agents", { view: "requests", request: a.access.consent_id })}>
                {a.access.consent_id}
              </a>{" "}
              ({a.access.status}), for the purpose “automation”, inside:
            </p>
            <ScopeList lines={a.access.scope} className="mt-1" />
          </>
        ) : (
          <p className="mt-2 text-xs text-bad-fg">It has no access on record, so every read it tries is refused.</p>
        )}
        <p className="mt-2 text-xs text-muted-foreground">
          For <a className="item-link" href={href("/workflows", { wf: a.workflow_id })}>{a.workflow?.title ?? a.workflow_id}</a>
          {a.workflow && a.workflow.steps.length > 0 && `, steps ${a.workflow.steps.map((s) => s.n).join(", ")}`} · approved{" "}
          {fmtWhen(a.approved_at)}
          {a.repaired_at && ` · repaired ${fmtWhen(a.repaired_at)}`} · tools {a.tools.join(", ")}
        </p>
        {a.owner_keeps.length > 0 && <p className="mt-1 text-xs text-muted-foreground">Stays with you: {a.owner_keeps.join("; ")}.</p>}
      </section>
      {!d ? (
        full.error ? (
          <ErrorBlock title="Couldn't load its details" error={full.error} onRetry={full.reload} className="py-4" />
        ) : (
          <LoadingBlock label="Loading its details…" className="py-4" />
        )
      ) : (
        <>
          <section aria-label="Its file">
            <Button size="xs" variant="ghost" className="-ml-1.5" aria-expanded={showFile} onClick={() => setShowFile((v) => !v)}>
              {showFile ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} Its file, as memoryd runs it
            </Button>
            {showFile && (
              <pre className="mt-1 max-h-[360px] overflow-auto rounded-md border bg-muted/40 p-2 font-mono text-xs whitespace-pre-wrap">
                {d.file ?? "The file is missing."}
              </pre>
            )}
          </section>
          <section aria-label="Every result it kept" className="space-y-2">
            <div className="text-xs font-medium text-muted-foreground">
              Results it kept ({d.results?.length ?? 0}; the latest 20 stay, and Forget removes any built from what you forget)
            </div>
            {(d.results ?? []).map((r) => (
              <div key={r.run_id} className="rounded-md border">
                <ResultHead r={r} />
                <ResultBody r={r} />
              </div>
            ))}
            {(d.runs ?? []).some((r) => r.error) && (
              <div className="text-xs text-muted-foreground">
                Last error: {(d.runs ?? []).find((r) => r.error)?.error} ({fmtAgo((d.runs ?? []).find((r) => r.error)?.finished_at ?? null)})
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
