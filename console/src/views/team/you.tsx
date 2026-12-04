// You and your spaces: the owner's identity and fingerprint, and the folders they share with teammates.
import { useState } from "react"
import { FolderOpen, FolderPlus, KeyRound, LogIn, Plus } from "lucide-react"
import { api, type TeamOverview } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhenDay } from "@/lib/format"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Pill } from "@/components/bits"
import { PathText } from "@/components/path"
import { Fingerprint, Panel, plural } from "./bits"

export function YouPanel({ o, onChanged }: { o: TeamOverview; onChanged: () => void }) {
  const changed = () => {
    onChanged()
    invalidate("team")
  }
  return (
    <Panel
      id="team-you"
      title="You and your spaces"
      description="A team space is a folder every member's Mac can reach: a synced drive, a network share or a git repository. Memory Layer reads and writes files there and never syncs the folder itself."
    >
      {o.identity ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-start gap-3 rounded-lg border bg-background/60 p-3">
            <KeyRound className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
            <div className="min-w-0 flex-1 space-y-1">
              <p className="text-[13px] font-medium">{o.identity.name}</p>
              <p className="text-xs text-muted-foreground">
                Your fingerprint: <Fingerprint value={o.identity.fingerprint} />
              </p>
              <p className="text-xs text-muted-foreground">
                Read it to a teammate in person or on a call: they compare it with what their Memory Layer shows before they pin you, so
                nobody else can pass as you in the folder.
              </p>
            </div>
          </div>
          <Spaces o={o} />
          <SpaceForms first={o.spaces.length === 0} onChanged={changed} />
        </div>
      ) : (
        <CreateIdentity onChanged={changed} />
      )}
    </Panel>
  )
}

function CreateIdentity({ onChanged }: { onChanged: () => void }) {
  const { online } = useConnection()
  const [name, setName] = useState("")
  const [busy, setBusy] = useState(false)
  return (
    <form
      className="space-y-2"
      onSubmit={async (e) => {
        e.preventDefault()
        setBusy(true)
        const r = await runAction(() => api.createTeamIdentity(name.trim()), "Your team identity is ready")
        setBusy(false)
        if (r) onChanged()
      }}
    >
      <p className="text-[13px] font-medium">Create your team identity</p>
      <p className="text-xs text-muted-foreground">
        Memory Layer makes a key pair on this Mac. Teammates see the name you give here and your key's fingerprint; the private keys never
        leave this Mac. Your identity cannot be renamed or replaced later.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <label className="sr-only" htmlFor="team-name">
          Your name
        </label>
        <Input
          id="team-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="The name your teammates will recognise"
          className="h-8 max-w-sm text-[13px]"
          maxLength={80}
        />
        <Button size="sm" type="submit" disabled={!online || busy || !name.trim()}>
          <Plus aria-hidden /> Create identity
        </Button>
      </div>
    </form>
  )
}

function Spaces({ o }: { o: TeamOverview }) {
  if (o.spaces.length === 0) {
    return <p className="text-xs text-muted-foreground">You have not joined a space yet. Create one in a folder, or join one a teammate made.</p>
  }
  return (
    <ul className="divide-y rounded-lg border" aria-label="Your spaces">
      {o.spaces.map((s) => (
        <li key={s.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2 text-[12.5px]">
          <FolderOpen className="size-4 shrink-0 text-muted-foreground" aria-hidden />
          <span className="font-medium">{s.name}</span>
          <PathText path={s.path} className="min-w-0 flex-1 text-muted-foreground" />
          <Pill tone={s.reachable ? "ok" : "warn"} dot>
            {s.reachable ? "Folder reachable" : "Folder not reachable"}
          </Pill>
          <span className="text-xs text-muted-foreground">
            {plural(s.pinned, "member")} pinned · {plural(s.shared, "item")} shared · joined {fmtWhenDay(s.joined)}
          </span>
        </li>
      ))}
    </ul>
  )
}

function SpaceForms({ first, onChanged }: { first: boolean; onChanged: () => void }) {
  const { online } = useConnection()
  const [open, setOpen] = useState<"create" | "join" | null>(first ? "create" : null)
  const [path, setPath] = useState("")
  const [name, setName] = useState("")
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    setBusy(true)
    const r =
      open === "create"
        ? await runAction(() => api.createSpace(path.trim(), name.trim()), (x) => `Created the space “${x.name}”`)
        : await runAction(() => api.joinSpace(path.trim()), (x) => `Joined “${x.name}”`)
    setBusy(false)
    if (r) {
      setPath("")
      setName("")
      setOpen(null)
      onChanged()
    }
  }
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2" role="group" aria-label="Add a space">
        <Button size="xs" variant={open === "create" ? "secondary" : "outline"} aria-pressed={open === "create"} onClick={() => setOpen(open === "create" ? null : "create")}>
          <FolderPlus aria-hidden /> Create a space in a folder
        </Button>
        <Button size="xs" variant={open === "join" ? "secondary" : "outline"} aria-pressed={open === "join"} onClick={() => setOpen(open === "join" ? null : "join")}>
          <LogIn aria-hidden /> Join a space
        </Button>
      </div>
      {open && (
        <form
          className="space-y-2 rounded-lg border p-3"
          aria-label={open === "create" ? "Create a space" : "Join a space"}
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
        >
          <p className="text-xs text-muted-foreground">
            {open === "create"
              ? "Memory Layer makes the folder a team space and writes your card (your name and public keys) into it. Teammates join by pointing their Memory Layer at the same folder."
              : "Point at a folder a teammate made into a space. Memory Layer writes your card into it. Nobody reads your items, and you read nobody's, until you pin each other."}
          </p>
          <label className="block space-y-1 text-xs text-muted-foreground">
            Folder (full path)
            <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/Users/you/Shared/orbit-team" className="h-8 font-mono text-xs text-foreground" />
          </label>
          {open === "create" && (
            <label className="block space-y-1 text-xs text-muted-foreground">
              Space name
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Orbit support" className="h-8 text-[13px] text-foreground" maxLength={120} />
            </label>
          )}
          <div className="flex gap-2">
            <Button size="sm" type="submit" disabled={!online || busy || !path.trim() || (open === "create" && !name.trim())}>
              {open === "create" ? "Create space" : "Join space"}
            </Button>
            <Button size="sm" type="button" variant="ghost" onClick={() => setOpen(null)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </div>
  )
}
