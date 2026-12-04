// Reuse a workflow: a SKILL.md for agents and a step-by-step guide for people, drafted by Claude on request.
import { useState } from "react"
import { ChevronDown, ChevronRight, Download, FileText, Loader2, Play, ReceiptText, Sparkles } from "lucide-react"
import { toast } from "sonner"
import { api, type GuideDraft, type Receipt, type SkillDraft, type WorkflowDetail } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtAgo, fmtWhen } from "@/lib/format"
import { href, useAsync } from "@/lib/hooks"
import { Button } from "@/components/ui/button"
import { CopyButton, SectionLabel } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { PathText } from "@/components/path"
import { plural } from "./labels"

export function Reuse({ d, onChanged }: { d: WorkflowDetail; onChanged: () => void }) {
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const [busy, setBusy] = useState<"skill" | "sop" | "install" | null>(null)
  const w = d.workflow
  const draft = async (kind: "skill" | "sop") => {
    setBusy(kind)
    await runAction(() => api.draftWorkflow(w.id, kind), kind === "skill" ? "Skill drafted" : "Guide drafted")
    setBusy(null)
    onChanged()
  }
  const install = async () => {
    setBusy("install")
    const r = await runAction(() => api.installSkill(w.id))
    setBusy(null)
    if (r?.installed) toast.success(`Installed for ${plural(r.installed.paths.length, "agent")}`)
    onChanged()
  }
  const stale = (rev?: number) => rev != null && rev !== w.revision
  // Each draft writes a receipt (what was sent to the model, by reference). Read when a receipt is written, not polled.
  const drafts = useAsync(() => api.receipts({ workflow: w.id, tool: "draft_workflow", limit: 20 }).then((d) => d.receipts), [w.id], {
    enabled: online,
    refreshOn: ["receipt"],
  })
  const lastDraft = (kind: "skill" | "sop") => drafts.data?.find((r) => r.kind === kind) ?? null
  return (
    <section data-tour="workflow-reuse" aria-labelledby="wf-reuse" className="rounded-xl border bg-card p-4 shadow-xs">
      <SectionLabel>
        <span id="wf-reuse">Reuse it</span>
      </SectionLabel>
      <p className="mt-1 text-xs text-muted-foreground">
        Claude drafts these from this map alone (its steps and quotes, already masked), only when you press the button. Nothing is installed
        unless you install it.
      </p>
      <div className="mt-3 grid grid-cols-1 gap-3 @3xl/main:grid-cols-2">
        <div className="rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <Sparkles className="size-4 text-sky-600" aria-hidden />
            <h3 className="text-[13px] font-medium">Agent skill</h3>
            <span className="flex-1" />
            <Button size="xs" variant="outline" disabled={busy !== null || !online} onClick={() => draft("skill")}>
              {busy === "skill" ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} {d.skill ? "Redraft skill" : "Draft skill"}
            </Button>
          </div>
          {d.skill ? (
            <SkillView s={d.skill} stale={stale(d.skill.workflowRevision)} busy={busy === "install"} canInstall={online && busy === null} onInstall={install} demo={demo} />
          ) : (
            <p className="mt-2 text-xs text-muted-foreground">A SKILL.md your agents load when this job comes up, with a link back to the verified map.</p>
          )}
          <DraftReceipt r={lastDraft("skill")} />
        </div>
        <div className="rounded-lg border p-3">
          <div className="flex items-center gap-2">
            <FileText className="size-4 text-sky-600" aria-hidden />
            <h3 className="text-[13px] font-medium">Step-by-step guide</h3>
            <span className="flex-1" />
            <Button size="xs" variant="outline" disabled={busy !== null || !online} onClick={() => draft("sop")}>
              {busy === "sop" ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />} {d.guide ? "Redraft guide" : "Draft guide"}
            </Button>
          </div>
          {d.guide ? (
            <GuideView g={d.guide} stale={stale(d.guide.workflowRevision)} />
          ) : (
            <p className="mt-2 text-xs text-muted-foreground">A procedure a new teammate could follow, with what to expect after each step.</p>
          )}
          <DraftReceipt r={lastDraft("sop")} />
        </div>
      </div>
    </section>
  )
}

/** The receipt the last draft wrote: whether anything was sent to a model, and a link to the full record. */
function DraftReceipt({ r }: { r: Receipt | null }) {
  if (!r) return null
  return (
    <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
      <ReceiptText className="size-3.5 shrink-0" aria-hidden />
      <span>
        Last drafted {fmtWhen(r.ts)}
        {r.sent_to_model ? `: this map was sent to ${r.model ?? "the model"}.` : ": nothing was sent to a model."}{" "}
        <a href={href("/receipts", { seq: String(r.seq) })} className="item-link underline">
          Receipt #{r.seq}
        </a>
      </span>
    </p>
  )
}

function SkillView({
  s,
  stale,
  busy,
  canInstall,
  onInstall,
  demo,
}: {
  s: SkillDraft
  stale: boolean
  busy: boolean
  canInstall: boolean
  onInstall: () => void
  demo: boolean
}) {
  const [open, setOpen] = useState(false)
  const [asking, setAsking] = useState(false)
  const body = `---\nname: ${s.name}\ndescription: ${JSON.stringify(s.description)}\n---\n\n${s.instructions}\n`
  return (
    <div className="mt-2 space-y-2 text-xs">
      <div>
        <span className="font-mono text-xs font-medium">{s.name}</span>
        <p className="text-muted-foreground">{s.description}</p>
      </div>
      {stale && <p className="text-warn-fg">The workflow changed since this draft. Redraft it to include the changes.</p>}
      <div className="flex flex-wrap gap-1.5">
        <Button size="xs" variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-controls={`skill-${s.name}`}>
          {open ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} SKILL.md
        </Button>
        <CopyButton text={body} ariaLabel="Copy SKILL.md" />
        <Button size="xs" disabled={busy || !canInstall} onClick={() => setAsking(true)}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Download aria-hidden />} {s.installed ? "Install again" : "Install"}
        </Button>
      </div>
      {open && (
        <pre id={`skill-${s.name}`} className="max-h-72 overflow-auto rounded-md bg-muted/60 p-2 font-mono text-xs whitespace-pre-wrap">
          {body}
        </pre>
      )}
      {s.installed && (
        <div className="text-xs text-muted-foreground">
          Installed {fmtAgo(s.installed.at)}
          {demo ? " in the sandbox's agent folder" : ""}:
          <ul className="mt-0.5 space-y-0.5">
            {s.installed.paths.map((p) => (
              <li key={p} className="flex min-w-0">
                <PathText path={p} />
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-xs text-muted-foreground">Drafted by {s.by === "recorded" ? "Claude (recorded for the demo)" : `Claude ${s.by}`}. Not execution-tested.</p>
      <InstallDialog open={asking} onOpenChange={setAsking} name={s.name} demo={demo} onConfirm={onInstall} />
    </div>
  )
}

/** Says where Install writes before it writes anything. memoryd lists the folders when it can (skill-targets). */
function InstallDialog({
  open,
  onOpenChange,
  name,
  demo,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  name: string
  demo: boolean
  onConfirm: () => void
}) {
  const targets = useAsync(() => api.skillTargets().then((r) => r.targets), [], { enabled: open })
  const listed = targets.data && targets.data.length > 0 ? targets.data : null
  return (
    <ConfirmDialog open={open} onOpenChange={onOpenChange} title={`Install “${name}” for your agents?`} confirmLabel="Install" onConfirm={onConfirm}>
      {listed ? (
        <>
          <p>
            Memory Layer will write this SKILL.md, and a small file linking it back to this workflow, into a folder named{" "}
            <code className="font-mono text-xs text-foreground">{name}</code> inside each of these
            {demo ? " (the sandbox's own agent folders, not your real ones)" : ""}:
          </p>
          <ul className="space-y-0.5 rounded-md bg-muted/60 px-2 py-1.5 text-foreground">
            {listed.map((t) => (
              <li key={t} className="flex min-w-0">
                <PathText path={t} max={56} />
              </li>
            ))}
          </ul>
        </>
      ) : targets.error ? (
        <p className="text-bad-fg">memoryd could not say where it would write ({targets.error.message}). Cancel and try again.</p>
      ) : (
        <p>Checking where it would go…</p>
      )}
      <p>
        An earlier copy of this skill there is replaced. Agents that load skills from those folders read it when this job comes up; it holds
        the steps and quotes drafted from this map, already masked. Forget does not remove installed skills: delete the folder to remove one.
      </p>
    </ConfirmDialog>
  )
}

function GuideView({ g, stale }: { g: GuideDraft; stale: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <div className="mt-2 space-y-2 text-xs">
      <div>
        <span className="font-medium">{g.title}</span>
        <p className="text-muted-foreground">{g.summary}</p>
      </div>
      {stale && <p className="text-warn-fg">The workflow changed since this draft. Redraft it to include the changes.</p>}
      <Button size="xs" variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} {plural(g.steps.length, "step")}
      </Button>
      {open && (
        <div className="space-y-2">
          {g.prerequisites.length > 0 && <p className="text-muted-foreground">Before you start: {g.prerequisites.join("; ")}</p>}
          <ol className="list-decimal space-y-1.5 pl-5">
            {g.steps.map((st) => (
              <li key={st.title}>
                <b className="font-medium">{st.title}.</b> {st.instruction}
                <div className="text-muted-foreground">You should see: {st.expectedResult}</div>
              </li>
            ))}
          </ol>
          {g.inputsAndOutputs && g.inputsAndOutputs.length > 0 && (
            <div>
              <p className="font-medium">Inputs and outputs</p>
              <ul className="space-y-0.5 text-muted-foreground">
                {g.inputsAndOutputs.map((v) => (
                  <li key={v.name}>
                    <span className="font-mono text-foreground">{`{${v.name}}`}</span> ({v.kind}){v.description ? `: ${v.description}` : ""}
                    {v.usedIn.length > 0 && ` · used in ${v.usedIn.join(", ")}`}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {g.exceptions.length > 0 && <p className="text-muted-foreground">Exceptions: {g.exceptions.join(" · ")}</p>}
          {g.questions.length > 0 && <p className="text-warn-fg">Ask the owner: {g.questions.join(" · ")}</p>}
        </div>
      )}
    </div>
  )
}
