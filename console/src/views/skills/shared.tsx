// Pieces the Skills screen's lists share: install states, the install confirmation, counting words.
import type { InstallFileState } from "@/lib/api"
import { useAppState } from "@/lib/app-data"
import { Pill, type Tone } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { PathText, tildePath } from "@/components/path"

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

export const FILE_STATE: Record<InstallFileState, { label: string; tone: Tone }> = {
  matches: { label: "Matches the draft", tone: "ok" },
  differs: { label: "Differs from the draft", tone: "warn" },
  missing: { label: "File missing", tone: "bad" },
  unreadable: { label: "Can't be read", tone: "bad" },
  draft_deleted: { label: "Draft deleted; the file is yours", tone: "muted" },
}

export function InstallPills({ states, installed }: { states: { path: string; state: InstallFileState }[]; installed: boolean }) {
  if (!installed) return <Pill>Not installed</Pill>
  const worst = states.find((x) => x.state !== "matches")
  const st = FILE_STATE[worst?.state ?? "matches"]
  return (
    <Pill tone={st.tone} title={states.map((x) => `${tildePath(x.path)}: ${FILE_STATE[x.state].label}`).join("\n")}>
      Installed · {st.label.toLowerCase()}
    </Pill>
  )
}

/** Says exactly where Install writes before it writes anything: the folders memoryd will write into. */
export function InstallDialog({
  open,
  onOpenChange,
  name,
  targets,
  what,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  name: string
  targets: string[]
  what: string
  onConfirm: () => void
}) {
  const demo = useAppState((s) => !!s.status?.demo)
  return (
    <ConfirmDialog open={open} onOpenChange={onOpenChange} title={`Install “${name}” for your agents?`} confirmLabel="Install" onConfirm={onConfirm}>
      <p>
        Memory Layer will write a SKILL.md, and a small file linking it back to {what}, into a folder named{" "}
        <code className="font-mono text-xs text-foreground">{name}</code> inside each of these
        {demo ? " (the sandbox's own agent folders, not your real ones)" : ""}, and nowhere else:
      </p>
      <ul className="space-y-0.5 rounded-md bg-muted/60 px-2 py-1.5 text-foreground">
        {targets.map((t) => (
          <li key={t} className="flex min-w-0">
            <PathText path={t} max={56} />
          </li>
        ))}
      </ul>
      <p>
        Agents that load skills from those folders read it when the job comes up. It holds the description and instructions, not the quotes.
        An installed skill is your file: Forget and Dismiss leave it, so delete the folder to remove it.
      </p>
    </ConfirmDialog>
  )
}
