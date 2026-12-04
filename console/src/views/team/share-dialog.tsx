// Share with your team: choose blocks, edit them, and see exactly the bytes that will be sealed before pressing Share.
// The preview is re-asked ~400 ms after the last change; Share sends the preview's `confirm`, so what is sealed is what
// was shown. Also serves "Share again" from What you shared.
import { useRef, useState, type ReactNode } from "react"
import { toast } from "sonner"
import { Loader2, Lock, Share2, Trash2, Undo2, Users } from "lucide-react"
import {
  api,
  toApiError,
  type BlockId,
  type CatalogWorkflow,
  type OverviewValue,
  type PreviewBlock,
  type ShareBody,
  type ShareOptions,
  type ShareSource,
  type StepValue,
} from "@/lib/api"
import { errorText, useConnection } from "@/lib/app-data"
import { fmtNumber } from "@/lib/format"
import { href, useAsync, useDebounced } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Textarea } from "@/components/ui/textarea"
import { ErrorBlock, LoadingBlock } from "@/components/states"
import { plural } from "./bits"

/** The one entry point from a workflow: only on a reviewed workflow that is not archived. */
export function ShareWithTeamButton({ w }: { w: CatalogWorkflow }) {
  const { online } = useConnection()
  const [open, setOpen] = useState(false)
  if (w.reviewStatus !== "reviewed" || w.archived) return null
  return (
    <>
      <Button size="xs" variant="outline" disabled={!online} onClick={() => setOpen(true)}>
        <Share2 aria-hidden /> Share with your team
      </Button>
      <ShareDialog open={open} onOpenChange={setOpen} source={{ kind: "workflow", id: w.id }} title={w.title} />
    </>
  )
}

export function ShareDialog({
  open,
  onOpenChange,
  source,
  title,
  space,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  source: ShareSource
  title?: string | null
  /** Share again: the space it was shared in. */
  space?: string
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{title ? `Share “${title}” with your team` : "Share with your team"}</DialogTitle>
          <DialogDescription>
            Choose what to include and edit it. Below is exactly what will be sealed for your teammates. Nothing leaves this Mac until you
            press Share.
          </DialogDescription>
        </DialogHeader>
        {open && <ShareForm source={source} initialSpace={space} onDone={() => onOpenChange(false)} />}
      </DialogContent>
    </Dialog>
  )
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

function ShareForm({ source, initialSpace, onDone }: { source: ShareSource; initialSpace?: string; onDone: () => void }) {
  const { online } = useConnection()
  const team = useAsync(() => api.team(), [], { enabled: online, refreshOn: ["team"] })
  const o = team.data
  if (!o) {
    return team.error ? (
      <ErrorBlock title="Couldn't read your team" error={team.error} onRetry={team.reload} className="py-6" />
    ) : (
      <LoadingBlock label="Loading your team…" className="py-6" />
    )
  }
  if (!o.identity || o.spaces.length === 0) {
    return (
      <div className="space-y-2 rounded-lg border p-4 text-[13px]">
        <p className="font-medium">{!o.identity ? "You have no team identity yet." : "You have not joined a team space yet."}</p>
        <p className="text-xs text-muted-foreground">
          {!o.identity
            ? "Create your identity and create or join a space on the Team screen, then share from here."
            : "Create a space in a folder your teammates can reach, or join theirs, on the Team screen."}
        </p>
        <Button size="sm" variant="outline" asChild>
          <a href={href("/team")} onClick={onDone}>
            <Users aria-hidden /> Open Team
          </a>
        </Button>
      </div>
    )
  }
  const space = initialSpace && o.spaces.some((s) => s.id === initialSpace) ? initialSpace : o.spaces[0].id
  return <Composer source={source} spaces={o.spaces} initialSpace={space} sharedBefore={o.shared_before} notice={o.notice} onDone={onDone} />
}

function Composer({
  source,
  spaces,
  initialSpace,
  sharedBefore,
  notice,
  onDone,
}: {
  source: ShareSource
  spaces: { id: string; name: string }[]
  initialSpace: string
  sharedBefore: boolean
  notice: string
  onDone: () => void
}) {
  const { online } = useConnection()
  const [space, setSpace] = useState(initialSpace)
  /** Blocks the owner turned on or off, against each block's default. */
  const [toggles, setToggles] = useState<Partial<Record<BlockId, boolean>>>({})
  /** The editors' current values, by block. */
  const [drafts, setDrafts] = useState<Partial<Record<BlockId, unknown>>>({})
  const [sending, setSending] = useState(false)
  /** Each block's value as memoryd last showed it without an edit of yours: an edit is sent only when it differs. */
  const pristine = useRef<Partial<Record<BlockId, unknown>>>({})
  const defaults = useRef<Partial<Record<BlockId, boolean>>>({})

  const edits: Partial<Record<BlockId, unknown>> = {}
  for (const [id, v] of Object.entries(drafts) as [BlockId, unknown][]) {
    const on = toggles[id] ?? defaults.current[id] ?? true
    if (on && !same(v, pristine.current[id])) edits[id] = v
  }
  const options: ShareOptions = {}
  if (Object.keys(toggles).length) options.blocks = toggles
  if (Object.keys(edits).length) options.edits = edits
  const liveKey = JSON.stringify({ space, source, options } satisfies ShareBody)
  const key = useDebounced(liveKey, 400)
  const pv = usePreview(key, online)
  const p = pv.data
  if (p) {
    for (const b of p.blocks) {
      defaults.current[b.id] = b.default
      if (!b.edited) pristine.current[b.id] = b.value
    }
  }
  const upToDate = !!p && pv.current && !pv.stale && key === liveKey
  const canShare = online && upToDate && !!p && !p.too_large && !sending

  const blockOn = (b: PreviewBlock) => toggles[b.id] ?? b.default
  const toggle = (b: PreviewBlock, on: boolean) =>
    setToggles((t) => {
      const next = { ...t }
      if (on === b.default) delete next[b.id]
      else next[b.id] = on
      return next
    })
  const edit = (b: PreviewBlock, v: unknown) => setDrafts((d) => ({ ...d, [b.id]: v }))
  const undo = (b: PreviewBlock) =>
    setDrafts((d) => {
      const next = { ...d }
      delete next[b.id]
      return next
    })

  const share = async () => {
    if (!p || !canShare) return
    setSending(true)
    try {
      const r = await api.teamShare({ ...(JSON.parse(key) as ShareBody), confirm: p.confirm })
      toast.success(
        `${r.update ? `Shared version ${r.version}` : "Shared"} with ${r.recipients.length ? plural(r.recipients.length, "teammate") : "only you so far"}` +
          (r.receipt_id != null ? `. Receipt #${r.receipt_id}` : ""),
      )
      invalidate("team", "receipt")
      onDone()
    } catch (e) {
      const err = toApiError(e)
      if (err.status === 409) {
        toast.error("Something changed since this preview, so nothing was shared. Check the new preview and press Share again.")
        pv.reload()
      } else {
        toast.error(errorText(err))
      }
    } finally {
      setSending(false)
    }
  }

  return (
    <div className="space-y-4">
      {spaces.length > 1 && (
        <label className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          Share in
          <Select value={space} onValueChange={setSpace}>
            <SelectTrigger size="sm" className="w-64 text-[12.5px] text-foreground" aria-label="Space">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {spaces.map((s) => (
                <SelectItem key={s.id} value={s.id} className="text-[12.5px]">
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>
      )}
      {!p ? (
        pv.error ? (
          <ErrorBlock title="Couldn't prepare the preview" error={pv.error} onRetry={pv.reload} className="py-6" />
        ) : (
          <LoadingBlock label="Preparing the preview…" className="py-6" />
        )
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <fieldset className="min-w-0 space-y-3">
            <legend className="mb-1 text-xs font-medium tracking-wide text-muted-foreground uppercase">What to include</legend>
            {p.blocks.map((b) => {
              const on = blockOn(b)
              const value = b.id in drafts ? drafts[b.id] : (pristine.current[b.id] ?? b.value)
              return (
                <div key={b.id} className="space-y-2 rounded-lg border p-2.5">
                  <div className="flex items-center gap-2">
                    <input
                      id={`share-block-${b.id}`}
                      type="checkbox"
                      className="size-3.5 accent-primary"
                      checked={on}
                      disabled={!b.available}
                      onChange={(e) => toggle(b, e.target.checked)}
                    />
                    <label htmlFor={`share-block-${b.id}`} className="flex-1 text-[12.5px] font-medium">
                      {b.label}
                      {!b.available && <span className="ml-1.5 text-xs font-normal text-muted-foreground">(nothing to share)</span>}
                      {b.available && !b.default && <span className="ml-1.5 text-xs font-normal text-muted-foreground">(off by default)</span>}
                    </label>
                    {b.id in drafts && (
                      <Button size="xs" variant="ghost" onClick={() => undo(b)} aria-label={`Undo your edits to ${b.label}`}>
                        <Undo2 aria-hidden /> Undo edits
                      </Button>
                    )}
                  </div>
                  {on && b.available && value != null && (
                    <BlockEditor id={b.id} label={b.label} editable={b.editable} value={value} onChange={(v) => edit(b, v)} />
                  )}
                </div>
              )
            })}
          </fieldset>
          <div className="min-w-0 space-y-3">
            <div className="flex items-center gap-2 text-xs font-medium tracking-wide text-muted-foreground uppercase">
              Exactly what will be sealed
              {!upToDate && <Loader2 className="size-3.5 animate-spin" aria-label="Updating the preview" />}
            </div>
            <pre
              tabIndex={0}
              aria-label="The exact text that will be sealed"
              className="max-h-80 overflow-auto rounded-md border bg-muted/50 p-2.5 font-mono text-xs leading-relaxed whitespace-pre-wrap"
            >
              {p.plaintext}
            </pre>
            <ul className="space-y-1 text-xs">
              <li className={p.too_large ? "text-bad-fg" : "text-muted-foreground"}>
                {fmtNumber(p.size)} bytes of the {fmtNumber(p.limit)} allowed
                {p.too_large && ": too large to share. Turn off or shorten a block."}
              </li>
              <li className="text-muted-foreground">
                {Object.keys(p.mask_counts).length
                  ? `Masked before sealing: ${Object.entries(p.mask_counts)
                      .map(([k, n]) => `${n} ${k.toLowerCase().replace(/_/g, " ")}`)
                      .join(", ")}`
                  : "Nothing needed masking."}
              </li>
              <li className="flex items-start gap-1.5">
                <Lock className="mt-px size-3.5 shrink-0 text-muted-foreground" aria-hidden />
                <span>
                  {p.recipients.length
                    ? `Sealed for you and ${p.recipients.map((r) => r.name).join(", ")} in ${p.space_name}.`
                    : `Only you until you pin teammates in ${p.space_name}.`}
                </span>
              </li>
              {p.update && (
                <li className="text-muted-foreground">
                  You shared this before: this publishes version {p.version}, and teammates get it on their next scan.
                </li>
              )}
            </ul>
          </div>
        </div>
      )}
      {!sharedBefore && (p?.notice || notice) && (
        <p className="rounded-md border border-warn-bd bg-warn-bg px-3 py-2 text-xs text-warn-fg" role="note">
          {p?.notice || notice}
        </p>
      )}
      <DialogFooter>
        <Button variant="ghost" size="sm" onClick={onDone}>
          Cancel
        </Button>
        <Button size="sm" disabled={!canShare} onClick={share}>
          {sending ? <Loader2 className="animate-spin" aria-hidden /> : <Share2 aria-hidden />} Share
        </Button>
      </DialogFooter>
    </div>
  )
}

/** The preview for exactly these (debounced) inputs. */
function usePreview(key: string, online: boolean) {
  return useAsync(() => api.teamPreview(JSON.parse(key) as ShareBody), [key], { enabled: online })
}

/** Keeps a text field as typed, and takes the outside value again only when it changes for another reason (an undo, a new preview). */
function useTyped<T>(v: T, format: (v: T) => string, parse: (s: string) => T): [string, (s: string) => T] {
  const [text, setText] = useState(() => format(v))
  const [seen, setSeenValue] = useState(v)
  if (!same(v, seen)) {
    setSeenValue(v)
    if (!same(parse(text), v)) setText(format(v))
  }
  return [
    text,
    (s: string) => {
      setText(s)
      return parse(s)
    },
  ]
}

/* ---------------------------------------------------------------- editors */

function BlockEditor({
  id,
  label,
  editable,
  value,
  onChange,
}: {
  id: BlockId
  label: string
  editable: boolean
  value: unknown
  onChange: (v: unknown) => void
}) {
  if (!editable || id === "quotes" || id === "timing") {
    return (
      <>
        <pre className="max-h-40 overflow-auto rounded-md bg-muted/50 p-2 font-mono text-xs whitespace-pre-wrap">
          {typeof value === "string" ? value : JSON.stringify(value, null, 2)}
        </pre>
        <p className="text-xs text-muted-foreground">Can be turned off, not edited.</p>
      </>
    )
  }
  switch (id) {
    case "overview":
      return <OverviewEditor v={value as OverviewValue} onChange={onChange} />
    case "steps":
      return <StepsEditor v={value as StepValue[]} onChange={onChange} />
    case "variables":
    case "variations":
    case "handoffs":
      return <LinesEditor label={label} v={value as string[]} onChange={onChange} />
    case "variable_examples":
      return (
        <PairsEditor
          v={value as { name: string; example: string }[]}
          keyOf={(x) => x.name}
          textOf={(x) => x.example}
          withText={(x, t) => ({ ...x, example: t })}
          onChange={onChange}
          what="example"
        />
      )
    case "open_questions":
      return (
        <PairsEditor
          v={value as { step: number | string; text: string }[]}
          keyOf={(x) => `Step ${x.step}`}
          textOf={(x) => x.text}
          withText={(x, t) => ({ ...x, text: t })}
          onChange={onChange}
          what="question"
        />
      )
    case "skill":
      return <SkillEditor v={value as { name: string; description: string; instructions: string }} onChange={onChange} />
    default:
      return <pre className="max-h-40 overflow-auto rounded-md bg-muted/50 p-2 font-mono text-xs whitespace-pre-wrap">{JSON.stringify(value, null, 2)}</pre>
  }
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block space-y-0.5 text-xs text-muted-foreground">
      <span className="block">{label}</span>
      {children}
    </label>
  )
}

const inputCls = "h-7 text-xs text-foreground"
const areaCls = "min-h-14 text-xs text-foreground"

function OverviewEditor({ v, onChange }: { v: OverviewValue; onChange: (v: OverviewValue) => void }) {
  const set = (k: keyof OverviewValue, x: string | string[]) => onChange({ ...v, [k]: x })
  return (
    <div className="space-y-1.5">
      <Field label="Title">
        <Input className={inputCls} value={v.title ?? ""} onChange={(e) => set("title", e.target.value)} />
      </Field>
      <Field label="Description">
        <Textarea className={areaCls} value={v.description ?? ""} onChange={(e) => set("description", e.target.value)} />
      </Field>
      <Field label="Trigger">
        <Input className={inputCls} value={v.trigger ?? ""} onChange={(e) => set("trigger", e.target.value)} />
      </Field>
      <Field label="Outcome">
        <Input className={inputCls} value={v.outcome ?? ""} onChange={(e) => set("outcome", e.target.value)} />
      </Field>
      <Field label="Apps (comma separated)">
        <CommaInput v={v.apps ?? []} onChange={(x) => set("apps", x)} />
      </Field>
    </div>
  )
}

/** A comma list kept as typed, so a trailing comma or space survives while typing. */
function CommaInput({ v, onChange }: { v: string[]; onChange: (v: string[]) => void }) {
  const [text, type] = useTyped(
    v,
    (x) => x.join(", "),
    (t) =>
      t
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean),
  )
  return <Input className={inputCls} value={text} onChange={(e) => onChange(type(e.target.value))} />
}

function StepsEditor({ v, onChange }: { v: StepValue[]; onChange: (v: StepValue[]) => void }) {
  const setStep = (i: number, s: StepValue) => onChange(v.map((x, j) => (j === i ? s : x)))
  return (
    <ol className="space-y-2">
      {v.map((s, i) => (
        <li key={i} className="space-y-1.5 rounded-md border bg-background/60 p-2">
          <div className="flex items-center gap-1.5">
            <span className="font-mono text-xs text-muted-foreground">{i + 1}.</span>
            <Input
              aria-label={`Step ${i + 1} name`}
              className={inputCls}
              value={s.name}
              onChange={(e) => setStep(i, { ...s, name: e.target.value })}
            />
            <Button size="icon-xs" variant="ghost" aria-label={`Remove step ${i + 1}`} onClick={() => onChange(v.filter((_, j) => j !== i))}>
              <Trash2 aria-hidden />
            </Button>
          </div>
          <Textarea
            aria-label={`Step ${i + 1} description`}
            className={areaCls}
            value={s.description}
            onChange={(e) => setStep(i, { ...s, description: e.target.value })}
          />
          {s.procedure.length > 0 && (
            <ul className="space-y-1">
              {s.procedure.map((p, k) => (
                <li key={k} className="flex items-center gap-1.5">
                  <span className="w-14 shrink-0 text-xs text-muted-foreground">{p.kind}</span>
                  <Input
                    aria-label={`Step ${i + 1}, ${p.kind} ${k + 1}`}
                    className={inputCls}
                    value={p.text}
                    onChange={(e) => setStep(i, { ...s, procedure: s.procedure.map((q, m) => (m === k ? { ...q, text: e.target.value } : q)) })}
                  />
                  <Button
                    size="icon-xs"
                    variant="ghost"
                    aria-label={`Remove ${p.kind} ${k + 1} from step ${i + 1}`}
                    onClick={() => setStep(i, { ...s, procedure: s.procedure.filter((_, m) => m !== k) })}
                  >
                    <Trash2 aria-hidden />
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ol>
  )
}

/** One item per line, kept as typed so a new empty line survives while typing. */
function LinesEditor({ label, v, onChange }: { label: string; v: string[]; onChange: (v: string[]) => void }) {
  const [text, type] = useTyped(
    v,
    (x) => x.join("\n"),
    (t) =>
      t
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean),
  )
  return (
    <Field label="One per line">
      <Textarea aria-label={`${label}, one per line`} className={areaCls} value={text} onChange={(e) => onChange(type(e.target.value))} />
    </Field>
  )
}

function PairsEditor<T>({
  v,
  keyOf,
  textOf,
  withText,
  onChange,
  what,
}: {
  v: T[]
  keyOf: (x: T) => string
  textOf: (x: T) => string
  withText: (x: T, t: string) => T
  onChange: (v: T[]) => void
  what: string
}) {
  return (
    <ul className="space-y-1">
      {v.map((x, i) => (
        <li key={i} className="flex items-center gap-1.5">
          <span className="w-28 shrink-0 truncate text-xs text-muted-foreground" title={keyOf(x)}>
            {keyOf(x)}
          </span>
          <Input
            aria-label={`${keyOf(x)} ${what}`}
            className={inputCls}
            value={textOf(x)}
            onChange={(e) => onChange(v.map((y, j) => (j === i ? withText(y, e.target.value) : y)))}
          />
          <Button size="icon-xs" variant="ghost" aria-label={`Remove the ${what} for ${keyOf(x)}`} onClick={() => onChange(v.filter((_, j) => j !== i))}>
            <Trash2 aria-hidden />
          </Button>
        </li>
      ))}
    </ul>
  )
}

function SkillEditor({
  v,
  onChange,
}: {
  v: { name: string; description: string; instructions: string }
  onChange: (v: { name: string; description: string; instructions: string }) => void
}) {
  return (
    <div className="space-y-1.5">
      <Field label="Name">
        <Input className={inputCls} value={v.name ?? ""} onChange={(e) => onChange({ ...v, name: e.target.value })} />
      </Field>
      <Field label="Description">
        <Textarea className={areaCls} value={v.description ?? ""} onChange={(e) => onChange({ ...v, description: e.target.value })} />
      </Field>
      <Field label="Instructions">
        <Textarea className="min-h-32 font-mono text-xs text-foreground" value={v.instructions ?? ""} onChange={(e) => onChange({ ...v, instructions: e.target.value })} />
      </Field>
    </div>
  )
}
