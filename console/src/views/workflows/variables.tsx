// Inputs and outputs: what changes from run to run, written into the workflow's text by name ("{Order}"), so a skill
// or guide drafted from it works for the next run, not only the one that was seen. The owner makes and changes them;
// the workflow agents only suggest, and memoryd keeps a suggestion only when every example value is word for word in a
// verified quote of the step it names.
//
// A variable is made from a value in the text: select it in the steps (a small "Make a variable" button appears), or,
// without a mouse, open "Make a variable", pick the place, and select the value in its read-only text with Shift and
// the arrow keys.
import { createContext, useContext, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react"
import { createPortal } from "react-dom"
import { Braces, Check, Loader2, Pencil, Plus, Sparkles, Trash2, X } from "lucide-react"
import { toast } from "sonner"
import {
  api,
  toApiError,
  type CatalogWorkflow,
  type VariableExample,
  type VariableKind,
  type VariableOp,
  type VariableSuggestion,
  type WorkflowVariable,
} from "@/lib/api"
import { errorText, useConnection } from "@/lib/app-data"
import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { EmptyState, Pill, SectionLabel } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"

const KIND_LABEL: Record<VariableKind, string> = { input: "Input", output: "Output" }
const KIND_HELP: Record<VariableKind, string> = { input: "what the job starts from", output: "what the job produces" }
/** memoryd's own limits (memoryd/workflows/variables.py). */
const NAME_CHARS = 100
const DESCRIPTION_CHARS = 1000
const VALUE_CHARS = 1000
const REF = /\{([^{}\n]{1,100})\}/g

/* ------------------------------------------------------------------ fields */

export interface Field {
  path: string
  label: string
  text: string
}

/** Every text field a variable can be used in, in reading order, labelled as memoryd labels them. */
export function fieldsOf(w: CatalogWorkflow): Field[] {
  const top: Field[] = [
    { path: "title", label: "Title", text: w.title },
    { path: "description", label: "Summary", text: w.description },
    { path: "trigger", label: "Starts when", text: w.trigger },
    { path: "outcome", label: "Ends with", text: w.outcome },
  ]
  const steps = w.stages.flatMap((s, i) => [
    { path: `stages[${i}].name`, label: `Step ${i + 1} · name`, text: s.name },
    { path: `stages[${i}].description`, label: `Step ${i + 1} · description`, text: s.description },
    ...s.procedure.map((p, j) => ({ path: `stages[${i}].procedure[${j}]`, label: `Step ${i + 1} · detail ${j + 1}`, text: p.text })),
  ])
  return [...top, ...steps].filter((f) => typeof f.text === "string")
}

function labelOf(fields: Field[], path: string): string {
  return fields.find((f) => f.path === path)?.label ?? path
}

/** The fields whose text writes "{name}" (memoryd sends `uses`; older answers are worked out here). */
function usesOf(v: WorkflowVariable, fields: Field[]): string[] {
  return v.uses ?? fields.filter((f) => f.text.includes(`{${v.name}}`)).map((f) => f.path)
}

/* ------------------------------------------------------------------ shared state */

interface Preset {
  field?: string
  value?: string
  /** The value with the "#" or "$" written right before it ("#onboarding"): a double-click selects a word without it. */
  longer?: string
  /** Add the value as an example of this variable instead of making a new one. */
  variableId?: string
}

interface Ctx {
  w: CatalogWorkflow
  fields: Field[]
  byName: Map<string, WorkflowVariable>
  /** Opens "Make a variable"; without a preset it starts from the text selected in the page, if any. */
  make: (preset?: Preset) => void
  /** Runs one operation against memoryd. Resolves to null when it worked, or to what went wrong. */
  run: (op: VariableOp, done?: string) => Promise<string | null>
}

const VariablesContext = createContext<Ctx | null>(null)

interface Pick {
  field: string
  value: string
  /** See Preset.longer. */
  longer?: string
  rect: DOMRect
}

/** Characters a double-click leaves out of a word that a value often starts with: a channel, a tag, an amount. */
const SIGILS = "#$"

/** `value` with the sigil right before it in the text, when there is one (`before` is the text before the value). */
function withSigil(before: string, value: string): string | undefined {
  const c = before.slice(-1)
  return c && SIGILS.includes(c) && !SIGILS.includes(value[0]) ? c + value : undefined
}

/** What is selected in the page, when it is plain text inside one field (never across a variable's chip). */
function readPick(): Pick | null {
  const sel = document.getSelection()
  if (!sel || sel.isCollapsed || sel.rangeCount === 0) return null
  const el = (n: Node | null) => (n instanceof Element ? n : (n?.parentElement ?? null))
  const a = el(sel.anchorNode)?.closest<HTMLElement>("[data-field]")
  if (!a || a !== el(sel.focusNode)?.closest<HTMLElement>("[data-field]")) return null
  const range = sel.getRangeAt(0)
  if (Array.from(a.querySelectorAll("[data-variable]")).some((c) => range.intersectsNode(c))) return null
  const raw = sel.toString()
  const value = raw.trim()
  if (!value || value.length > VALUE_CHARS || /[{}]/.test(value)) return null
  let longer: string | undefined
  if (raw.trimStart() === raw) {
    const head = document.createRange() // the field's text up to the selection: its last character is right before it
    head.setStart(a, 0)
    head.setEnd(range.startContainer, range.startOffset)
    longer = withSigil(head.toString(), value)
  }
  return { field: a.dataset.field ?? "", value, longer, rect: range.getBoundingClientRect() }
}

/** Wraps one workflow's page: step text shows variables as chips, and any of it can be made into a variable. */
export function VariablesProvider({ w, onChanged, children }: { w: CatalogWorkflow; onChanged: () => void; children: ReactNode }) {
  const [dialog, setDialog] = useState<{ n: number; preset: Preset } | null>(null)
  const [pick, setPick] = useState<Pick | null>(null)
  const pickRef = useRef<Pick | null>(null)
  const lastRevision = useRef(w.revision)
  const fields = useMemo(() => fieldsOf(w), [w])
  const byName = useMemo(() => new Map((w.variables ?? []).map((v) => [v.name, v])), [w.variables])

  useEffect(() => {
    const update = () => {
      pickRef.current = readPick()
      setPick(pickRef.current)
    }
    document.addEventListener("selectionchange", update)
    window.addEventListener("scroll", update, { capture: true, passive: true })
    return () => {
      document.removeEventListener("selectionchange", update)
      window.removeEventListener("scroll", update, { capture: true })
    }
  }, [])

  const value = useMemo<Ctx>(() => {
    const make = (preset?: Preset) => {
      const p = preset ?? (pickRef.current ? { field: pickRef.current.field, value: pickRef.current.value, longer: pickRef.current.longer } : {})
      setDialog((d) => ({ n: (d?.n ?? 0) + 1, preset: p }))
    }
    const run = async (op: VariableOp, done?: string) => {
      try {
        // A change answers with the new revision; use it until the refetch catches up, so two quick changes don't clash.
        const r = await api.workflowVariables(w.id, { ...op, expected_revision: Math.max(w.revision, lastRevision.current) })
        lastRevision.current = r.workflow.revision
        if (done) toast.success(done)
        onChanged()
        return null
      } catch (e) {
        return errorText(toApiError(e))
      }
    }
    return { w, fields, byName, make, run }
  }, [w, fields, byName, onChanged])

  return (
    <VariablesContext.Provider value={value}>
      {children}
      {pick && !dialog && <SelectionButton pick={pick} onMake={() => value.make({ field: pick.field, value: pick.value, longer: pick.longer })} />}
      {dialog && <MakeDialog key={dialog.n} preset={dialog.preset} onClose={() => setDialog(null)} />}
    </VariablesContext.Provider>
  )
}

function useVariables(): Ctx | null {
  return useContext(VariablesContext)
}

/** The button that appears under text selected in the workflow's steps. */
function SelectionButton({ pick, onMake }: { pick: Pick; onMake: () => void }) {
  const { online } = useConnection()
  if (!online || pick.rect.bottom < 0 || pick.rect.top > window.innerHeight) return null
  const left = Math.min(Math.max(8, pick.rect.left), window.innerWidth - 220)
  return createPortal(
    <div
      role="toolbar"
      aria-label="Selected text"
      style={{ position: "fixed", top: pick.rect.bottom + 6, left }}
      className="z-50 rounded-md border bg-popover p-0.5 shadow-md"
      // Keep the selection: a mouse press here would otherwise clear it before the click lands.
      onMouseDown={(e) => e.preventDefault()}
    >
      <Button size="xs" variant="ghost" onClick={onMake}>
        <Braces aria-hidden /> Make a variable
      </Button>
    </div>,
    document.body,
  )
}

/* ------------------------------------------------------------------ text with chips */

/**
 * A field's text with each "{name}" of a known variable shown as a named chip. `field` is the field's path
 * ("trigger", "stages[0].procedure[2]"), so text selected inside it can be made into a variable.
 */
export function VariableText({ text, field, className }: { text: string; field: string; className?: string }) {
  const ctx = useVariables()
  const parts = useMemo(() => {
    const out: (string | WorkflowVariable)[] = []
    let at = 0
    for (const m of text.matchAll(REF)) {
      const v = ctx?.byName.get(m[1])
      if (!v) continue
      out.push(text.slice(at, m.index), v)
      at = (m.index ?? 0) + m[0].length
    }
    out.push(text.slice(at))
    return out
  }, [text, ctx?.byName])
  return (
    <span data-field={field} className={className}>
      {parts.map((p, i) => (typeof p === "string" ? p : <Chip key={i} v={p} />))}
    </span>
  )
}

function Chip({ v }: { v: WorkflowVariable }) {
  return (
    <span
      data-variable={v.name}
      title={`${KIND_LABEL[v.kind]}${v.description ? `: ${v.description}` : ""}`}
      className="mx-px inline-flex items-baseline rounded-[4px] border border-violet-500/40 bg-violet-500/10 px-1 text-[0.95em] leading-tight font-medium text-violet-800 select-none dark:text-violet-200"
    >
      <span className="sr-only">{KIND_LABEL[v.kind]} variable </span>
      {v.name}
    </span>
  )
}

/* ------------------------------------------------------------------ the panel */

export function InputsAndOutputs() {
  const ctx = useVariables()
  const { online } = useConnection()
  const [error, setError] = useState<string | null>(null)
  if (!ctx) return null
  const { w, make } = ctx
  const variables = w.variables ?? []
  const suggestions = w.variableSuggestions ?? []
  return (
    <section data-tour="workflow-variables" aria-labelledby="wf-variables" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel
        right={
          <Button size="xs" variant="outline" disabled={!online || w.archived} onClick={() => make()}>
            <Plus aria-hidden /> Make a variable
          </Button>
        }
      >
        <span id="wf-variables">Inputs and outputs</span>
      </SectionLabel>
      <p className="mt-1 text-xs text-muted-foreground">
        What changes from run to run, written into the steps by name, so a skill or guide drafted from this map works for the next run
        too. Only you make or change these; the workflow agents can only suggest. Select a value in the steps to make one, or use the
        button: it lets you pick the text with the keyboard.
      </p>
      {error && (
        <p role="alert" className="mt-2 flex items-start gap-1.5 rounded-md border border-bad-bd bg-bad-bg px-2.5 py-1.5 text-xs text-bad-fg">
          <span className="flex-1">{error}</span>
          <button type="button" className="shrink-0 underline" onClick={() => setError(null)}>
            Dismiss
          </button>
        </p>
      )}
      {variables.length === 0 && suggestions.length === 0 ? (
        <EmptyState icon={Braces} title="No inputs or outputs yet" className="py-6">
          Select a value that changes between runs (an order number, an amount, a customer) in the steps above and choose Make a
          variable. The workflow agents may also suggest some after their next check.
        </EmptyState>
      ) : (
        <>
          {variables.length > 0 && (
            <ul className="mt-3 space-y-2">
              {variables.map((v) => (
                <VariableRow key={v.id} v={v} onError={setError} />
              ))}
            </ul>
          )}
          {suggestions.length > 0 && (
            <div className="mt-4">
              <h3 className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Sparkles className="size-3.5" aria-hidden /> Suggested by the workflow agents
              </h3>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Each example was checked word for word against a quote in the step it names. Using one writes its name into that step's
                text in place of the values; nothing changes until you choose.
              </p>
              <ul className="mt-2 space-y-2">
                {suggestions.map((s) => (
                  <SuggestionRow key={s.id} s={s} onError={setError} />
                ))}
              </ul>
            </div>
          )}
        </>
      )}
    </section>
  )
}

/** Name, kind and description, as a small form (editing a variable, or a suggestion before using it). */
function DetailsForm({
  initial,
  submitLabel,
  busy,
  onSubmit,
  onCancel,
}: {
  initial: { name: string; kind: VariableKind; description: string }
  submitLabel: string
  busy: boolean
  onSubmit: (d: { name: string; kind: VariableKind; description: string }) => void
  onCancel: () => void
}) {
  const [d, setD] = useState(initial)
  const id = useId()
  return (
    <form
      className="mt-2 space-y-2"
      onSubmit={(e) => {
        e.preventDefault()
        if (d.name.trim()) onSubmit({ ...d, name: d.name.trim(), description: d.description.trim() })
      }}
    >
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-[160px] flex-1 space-y-1 text-xs text-muted-foreground">
          Name
          <Input
            autoFocus
            required
            maxLength={NAME_CHARS}
            value={d.name}
            onChange={(e) => setD({ ...d, name: e.target.value.replace(/[{}]/g, "") })}
            className="h-8 text-[12.5px] text-foreground"
          />
        </label>
        <KindPicker id={id} value={d.kind} onChange={(kind) => setD({ ...d, kind })} />
      </div>
      <label className="block space-y-1 text-xs text-muted-foreground">
        Description
        <Textarea
          rows={2}
          maxLength={DESCRIPTION_CHARS}
          value={d.description}
          onChange={(e) => setD({ ...d, description: e.target.value })}
          className="text-[12.5px] text-foreground"
        />
      </label>
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={busy || !d.name.trim()}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />} {submitLabel}
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

function KindPicker({ id, value, onChange }: { id: string; value: VariableKind; onChange: (k: VariableKind) => void }) {
  return (
    <div className="space-y-1">
      <span id={`${id}-kind`} className="block text-xs text-muted-foreground">
        Kind
      </span>
      <ToggleGroup
        type="single"
        size="sm"
        variant="outline"
        value={value}
        onValueChange={(k) => k && onChange(k as VariableKind)}
        aria-labelledby={`${id}-kind`}
      >
        {(Object.keys(KIND_LABEL) as VariableKind[]).map((k) => (
          <ToggleGroupItem key={k} value={k} className="h-8 px-2.5 text-xs" title={KIND_HELP[k]}>
            {KIND_LABEL[k]}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
    </div>
  )
}

function Examples({ examples, fields, onRemove, busy }: { examples: VariableExample[]; fields: Field[]; onRemove?: (i: number) => void; busy?: boolean }) {
  if (examples.length === 0) return <p className="text-xs text-muted-foreground">No examples left.</p>
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Examples">
      {examples.map((e, i) => (
        <li key={i} className={cn("flex max-w-full flex-wrap items-center gap-x-2 gap-y-0.5", e.unquoted && e.value != null && "basis-full")}>
          <ExampleChip e={e} fields={fields} onRemove={onRemove && (() => onRemove(i))} busy={busy} />
          {e.unquoted && e.value != null && (
            <span className="text-xs text-muted-foreground">
              Not in a verified quote, so it is tied to every moment {e.field.startsWith("stages[") ? "this step" : "this workflow"} cites:
              forgetting any of them removes this example.
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}

function ExampleChip({ e, fields, onRemove, busy }: { e: VariableExample; fields: Field[]; onRemove?: () => void; busy?: boolean }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1 rounded-md border bg-background/60 py-0.5 pr-1 pl-2 text-xs">
      {e.value != null ? (
        <span className="truncate font-mono">{e.value}</span>
      ) : (
        <span className="text-muted-foreground italic">hidden: memory no longer holds the moment it came from</span>
      )}
      <span className="shrink-0 text-muted-foreground">· {labelOf(fields, e.field)}</span>
      {onRemove && (
        <Button
          size="icon-xs"
          variant="ghost"
          disabled={busy}
          aria-label={`Remove the example${e.value != null ? ` “${e.value}”` : ""} from ${labelOf(fields, e.field)}`}
          title="Remove this example"
          onClick={onRemove}
        >
          <X aria-hidden />
        </Button>
      )}
    </span>
  )
}

function VariableRow({ v, onError }: { v: WorkflowVariable; onError: (e: string | null) => void }) {
  const ctx = useVariables()!
  const { online } = useConnection()
  const [editing, setEditing] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)
  const uses = usesOf(v, ctx.fields)
  const go = async (op: VariableOp, done: string) => {
    setBusy(true)
    const err = await ctx.run(op, done)
    setBusy(false)
    onError(err)
    return !err
  }
  const disabled = busy || !online
  return (
    <li className="rounded-lg border p-3" aria-label={`${KIND_LABEL[v.kind]} ${v.name}`}>
      {editing ? (
        <DetailsForm
          initial={{ name: v.name, kind: v.kind, description: v.description }}
          submitLabel="Save"
          busy={busy}
          onCancel={() => setEditing(false)}
          onSubmit={async (d) => {
            const changed = {
              ...(d.name !== v.name && { name: d.name }),
              ...(d.kind !== v.kind && { kind: d.kind }),
              ...(d.description !== v.description && { description: d.description }),
            }
            if (Object.keys(changed).length === 0) return setEditing(false)
            const renamed = changed.name ? ` The text now says {${d.name}}.` : ""
            if (await go({ action: "update", variable_id: v.id, ...changed }, `Saved.${renamed}`)) setEditing(false)
          }}
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[13px] font-medium">{`{${v.name}}`}</span>
            <Pill tone={v.kind === "input" ? "muted" : "ok"}>{KIND_LABEL[v.kind]}</Pill>
            {v.suggested && <span className="text-xs text-muted-foreground">suggested by the agents, used by you</span>}
            <span className="flex-1" />
            <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label={`Rename or describe ${v.name}`} title="Rename or describe" onClick={() => setEditing(true)}>
              <Pencil aria-hidden />
            </Button>
            <Button size="icon-xs" variant="ghost" disabled={disabled} aria-label={`Delete ${v.name}`} title="Delete" onClick={() => setDeleting(true)}>
              <Trash2 aria-hidden />
            </Button>
          </div>
          {v.description && <p className="mt-1 text-[12.5px] text-muted-foreground">{v.description}</p>}
        </>
      )}
      <div className="mt-2 space-y-1.5 text-xs">
        <p className="text-muted-foreground">
          {uses.length > 0 ? (
            <>
              Used in {uses.map((p) => labelOf(ctx.fields, p)).join(", ")}.
            </>
          ) : (
            "Not used in the text any more: an edit removed it. Use everywhere puts it back wherever an example value is written."
          )}
        </p>
        <Examples examples={v.examples} fields={ctx.fields} busy={disabled} onRemove={(i) => void go({ action: "remove_example", variable_id: v.id, example: i }, "Example removed.")} />
        <div className="flex flex-wrap gap-1.5 pt-0.5">
          <Button size="xs" variant="outline" disabled={disabled || v.examples.length >= 20} onClick={() => ctx.make({ variableId: v.id })}>
            <Plus aria-hidden /> Add an example
          </Button>
          <Button
            size="xs"
            variant="outline"
            disabled={disabled || !v.examples.some((e) => e.value)}
            title="Write its name wherever an example value is written as plain text in this workflow"
            onClick={() => void go({ action: "apply", variable_id: v.id }, `The text now says {${v.name}} wherever an example was written.`)}
          >
            {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Braces aria-hidden />} Use everywhere
          </Button>
        </div>
      </div>
      <ConfirmDialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${v.name}”?`}
        confirmLabel="Delete"
        destructive
        onConfirm={() => void go({ action: "delete", variable_id: v.id }, `Deleted “${v.name}”. Its text is back.`)}
      >
        <p>
          Wherever the text says <code className="font-mono text-xs text-foreground">{`{${v.name}}`}</code>, the value it replaced goes
          back (or the plain name, where that value is no longer known). Its examples are deleted. The previous version stays under
          Earlier versions.
        </p>
      </ConfirmDialog>
    </li>
  )
}

function SuggestionRow({ s, onError }: { s: VariableSuggestion; onError: (e: string | null) => void }) {
  const ctx = useVariables()!
  const { online } = useConnection()
  const [editing, setEditing] = useState(false)
  const [busy, setBusy] = useState<"accept" | "dismiss" | null>(null)
  const go = async (op: VariableOp, done: string) => {
    setBusy(op.action === "dismiss" ? "dismiss" : "accept")
    const err = await ctx.run(op, done)
    setBusy(null)
    onError(err)
    return !err
  }
  const disabled = busy !== null || !online || !!ctx.w.archived
  const steps = [...new Set(s.examples.map((e) => labelOf(ctx.fields, e.field).split(" · ")[0]))]
  return (
    <li className="rounded-lg border border-dashed p-3" aria-label={`Suggested ${KIND_LABEL[s.kind].toLowerCase()} ${s.name}`}>
      {editing ? (
        <DetailsForm
          initial={{ name: s.name, kind: s.kind, description: s.description }}
          submitLabel="Use it"
          busy={busy === "accept"}
          onCancel={() => setEditing(false)}
          onSubmit={(d) => void go({ action: "accept", suggestion_id: s.id, ...d }, `Using “${d.name}”.`)}
        />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-[13px] font-medium">{`{${s.name}}`}</span>
            <Pill tone={s.kind === "input" ? "muted" : "ok"}>{KIND_LABEL[s.kind]}</Pill>
          </div>
          {s.description && <p className="mt-1 text-[12.5px] text-muted-foreground">{s.description}</p>}
        </>
      )}
      <div className="mt-2 space-y-1.5 text-xs">
        <Examples examples={s.examples} fields={ctx.fields} />
        <p className="text-muted-foreground">Using it writes {`{${s.name}}`} in place of these values in {steps.join(", ")}.</p>
        {!editing && (
          <div className="flex flex-wrap gap-1.5 pt-0.5">
            <Button size="xs" disabled={disabled} onClick={() => void go({ action: "accept", suggestion_id: s.id }, `Using “${s.name}”.`)}>
              {busy === "accept" ? <Loader2 className="animate-spin" aria-hidden /> : <Check aria-hidden />} Use it
            </Button>
            <Button size="xs" variant="outline" disabled={disabled} onClick={() => setEditing(true)}>
              <Pencil aria-hidden /> Edit, then use
            </Button>
            <Button
              size="xs"
              variant="ghost"
              disabled={disabled}
              title="The agents won't suggest this name again"
              onClick={() => void go({ action: "dismiss", suggestion_id: s.id }, `Dismissed “${s.name}”. It won't be suggested again.`)}
            >
              {busy === "dismiss" ? <Loader2 className="animate-spin" aria-hidden /> : <X aria-hidden />} Dismiss
            </Button>
          </div>
        )}
      </div>
    </li>
  )
}

/* ------------------------------------------------------------------ making one */

const NEW = "__new__"

/** Make a variable (or add an example to one) from a value in one field's text. Works from the keyboard alone. */
function MakeDialog({ preset, onClose }: { preset: Preset; onClose: () => void }) {
  const ctx = useVariables()!
  const { online } = useConnection()
  const { fields } = ctx
  const variables = ctx.w.variables ?? []
  const [target, setTarget] = useState(preset.variableId && variables.some((v) => v.id === preset.variableId) ? preset.variableId : NEW)
  const [field, setField] = useState(preset.field && fields.some((f) => f.path === preset.field) ? preset.field : (fields.find((f) => f.path.includes("procedure"))?.path ?? "trigger"))
  const [value, setValue] = useState(preset.value ?? "")
  const [longer, setLonger] = useState(preset.longer)
  const [details, setDetails] = useState<{ name: string; kind: VariableKind; description: string }>({ name: "", kind: "input", description: "" })
  const [discarding, setDiscarding] = useState(false)
  const [everywhere, setEverywhere] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const text = fields.find((f) => f.path === field)?.text ?? ""
  const v = variables.find((x) => x.id === target)
  const trimmed = value.trim()
  const found = !!trimmed && text.includes(trimmed)
  const ready = online && found && trimmed.length <= VALUE_CHARS && !/[{}]/.test(trimmed) && (!!v || !!details.name.trim())
  const id = useId()
  // The longer value is offered only while the value is still the word it was taken from, and the text holds both.
  const offerLonger = longer && trimmed && longer.endsWith(trimmed) && longer !== trimmed && text.includes(longer) ? longer : null
  // Typed something (a name, a description, or a value other than the one selected): ask before throwing it away.
  const typed = !!details.name.trim() || !!details.description.trim() || (!!trimmed && trimmed !== (preset.value ?? "").trim())
  const leave = (e: Event) => {
    if (!typed || busy) return
    e.preventDefault()
    setDiscarding(true)
  }

  const submit = async () => {
    if (!ready) return
    setBusy(true)
    const op: VariableOp = v
      ? { action: "add_example", variable_id: v.id, field, value: trimmed, everywhere }
      : { action: "create", name: details.name.trim(), kind: details.kind, description: details.description.trim(), field, value: trimmed, everywhere }
    const name = v ? v.name : details.name.trim()
    const err = await ctx.run(op, v ? `Added an example to “${name}”.` : `Made “${name}”. The text now says {${name}}.`)
    setBusy(false)
    if (err) setError(err)
    else onClose()
  }

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-[600px]" onInteractOutside={leave} onEscapeKeyDown={leave}>
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
        >
          <DialogHeader>
            <DialogTitle>{v ? `Another example of “${v.name}”` : "Make a variable"}</DialogTitle>
            <DialogDescription>
              Pick the place, then select the value in its text (Shift and the arrow keys work) or type it exactly. The text there will
              say its name instead. Links, code and other variables are never changed.
            </DialogDescription>
          </DialogHeader>
          {variables.length > 0 && (
            <label className="block space-y-1 text-xs text-muted-foreground">
              Make it
              <Select value={target} onValueChange={setTarget}>
                <SelectTrigger size="sm" className="w-full text-foreground">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NEW}>A new variable</SelectItem>
                  {variables.map((x) => (
                    <SelectItem key={x.id} value={x.id} disabled={x.examples.length >= 20}>
                      Another example of {x.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </label>
          )}
          <label className="block space-y-1 text-xs text-muted-foreground">
            Where
            <Select value={field} onValueChange={(f) => {
                setField(f)
                setError(null)
              }}>
              <SelectTrigger size="sm" className="w-full text-foreground">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="max-h-72">
                {fields.map((f) => (
                  <SelectItem key={f.path} value={f.path}>
                    <span className="font-medium">{f.label}</span>
                    <span className="max-w-[340px] truncate text-muted-foreground">{f.text}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </label>
          <label className="block space-y-1 text-xs text-muted-foreground">
            Its text (select the value here)
            <Textarea
              readOnly
              rows={3}
              value={text}
              onSelect={(e) => {
                const t = e.currentTarget
                const raw = t.value.slice(t.selectionStart, t.selectionEnd)
                const s = raw.trim()
                if (!s) return
                setValue(s)
                setLonger(raw.trimStart() === raw ? withSigil(t.value.slice(0, t.selectionStart), s) : undefined)
              }}
              className="font-mono text-[12.5px] text-foreground"
            />
          </label>
          <label className="block space-y-1 text-xs text-muted-foreground">
            Value
            <Input
              value={value}
              maxLength={VALUE_CHARS}
              onChange={(e) => {
                setValue(e.target.value)
                setError(null)
              }}
              aria-invalid={!!trimmed && !found}
              aria-describedby={`${id}-value-help`}
              className="h-8 font-mono text-[12.5px] text-foreground"
            />
            <span id={`${id}-value-help`} className={cn("block", trimmed && !found ? "text-warn-fg" : "text-muted-foreground")}>
              {!trimmed
                ? "One run's value, such as an order number or an amount."
                : /[{}]/.test(trimmed)
                  ? "Select plain text, not a variable."
                  : found
                    ? `Becomes {${v ? v.name : details.name.trim() || "name"}} in ${labelOf(fields, field)}${everywhere ? " and wherever else it is written" : ""}.`
                    : `That exact text isn't in ${labelOf(fields, field)}.`}
            </span>
          </label>
          {offerLonger && (
            <p className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <span>
                The text says <code className="font-mono text-foreground">{offerLonger}</code>: selecting a word leaves out the
                “{offerLonger[0]}”.
              </span>
              <Button type="button" size="xs" variant="outline" onClick={() => setValue(offerLonger)}>
                Use {offerLonger}
              </Button>
            </p>
          )}
          {!v && (
            <>
              <div className="flex flex-wrap items-end gap-2">
                <label className="min-w-[180px] flex-1 space-y-1 text-xs text-muted-foreground">
                  Name
                  <Input
                    required
                    maxLength={NAME_CHARS}
                    value={details.name}
                    placeholder="Order"
                    onChange={(e) => setDetails({ ...details, name: e.target.value.replace(/[{}]/g, "") })}
                    className="h-8 text-[12.5px] text-foreground"
                  />
                </label>
                <KindPicker id={id} value={details.kind} onChange={(kind) => setDetails({ ...details, kind })} />
              </div>
              <label className="block space-y-1 text-xs text-muted-foreground">
                Description (optional)
                <Textarea
                  rows={2}
                  maxLength={DESCRIPTION_CHARS}
                  value={details.description}
                  placeholder={details.kind === "input" ? "The order the refund is for." : "The refund's id, from the payments page."}
                  onChange={(e) => setDetails({ ...details, description: e.target.value })}
                  className="text-[12.5px] text-foreground"
                />
              </label>
            </>
          )}
          <div className="flex items-start gap-2.5 text-[12.5px]">
            <Switch id={`${id}-everywhere`} checked={everywhere} onCheckedChange={setEverywhere} aria-describedby={`${id}-everywhere-help`} className="mt-0.5" />
            <span>
              <label htmlFor={`${id}-everywhere`} className="font-medium">
                Everywhere in this workflow
              </label>
              <span id={`${id}-everywhere-help`} className="block text-xs text-muted-foreground">
                Also replace this value in every other place it is written as a whole value, not inside links, code or another
                variable.
              </span>
            </span>
          </div>
          {error && (
            <p role="alert" className="rounded-md border border-bad-bd bg-bad-bg px-2.5 py-1.5 text-xs text-bad-fg">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ready || busy}>
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Braces aria-hidden />} {v ? "Add example" : "Make variable"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
      <ConfirmDialog
        open={discarding}
        onOpenChange={setDiscarding}
        title="Discard this variable?"
        confirmLabel="Discard"
        cancelLabel="Keep editing"
        destructive
        onConfirm={onClose}
      >
        <p>What you entered here is not saved anywhere. Nothing in the workflow has changed.</p>
      </ConfirmDialog>
    </Dialog>
  )
}
