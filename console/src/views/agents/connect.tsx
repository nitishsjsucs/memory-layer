// Connect an agent: a name and id, then its token (shown once) and ready-made settings for the common agents.
import { useState } from "react"
import { KeyRound, Loader2, TriangleAlert } from "lucide-react"
import { api, type ConnectResult } from "@/lib/api"
import { refreshAppData, useAgents } from "@/lib/app-data"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { CopyButton } from "@/components/bits"

const PRESETS = [
  { id: "claude_code", name: "Claude Code" },
  { id: "cursor", name: "Cursor" },
  { id: "claude_desktop", name: "Claude Desktop" },
]

const slug = (s: string) =>
  s
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .slice(0, 40)

export function ConnectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const agents = useAgents().data ?? []
  const [name, setName] = useState("")
  const [id, setId] = useState("")
  const [idTouched, setIdTouched] = useState(false)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)
  const [result, setResult] = useState<ConnectResult | null>(null)

  const effectiveId = idTouched ? id : slug(name)
  const existing = agents.find((a) => a.id === effectiveId)

  const reset = () => {
    setName("")
    setId("")
    setIdTouched(false)
    setErr(null)
    setResult(null)
  }

  const submit = async () => {
    setBusy(true)
    setErr(null)
    try {
      const r = await api.connectAgent(effectiveId, name.trim() || effectiveId)
      setResult(r)
      refreshAppData()
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        onOpenChange(o)
        if (!o) window.setTimeout(reset, 200)
      }}
    >
      <DialogContent className="sm:max-w-[560px]">
        {!result ? (
          <>
            <DialogHeader>
              <DialogTitle>Connect an agent</DialogTitle>
              <DialogDescription>
                memoryd creates a token for this agent. It starts with no access beyond the grants in your policy.
              </DialogDescription>
            </DialogHeader>
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <Button
                  key={p.id}
                  size="xs"
                  variant={effectiveId === p.id ? "default" : "outline"}
                  onClick={() => {
                    setName(p.name)
                    setId(p.id)
                    setIdTouched(true)
                  }}
                >
                  {p.name}
                </Button>
              ))}
            </div>
            <form
              className="grid gap-3"
              onSubmit={(e) => {
                e.preventDefault()
                if (effectiveId) void submit()
              }}
            >
              <div className="grid gap-1.5">
                <Label htmlFor="agent-name">Name</Label>
                <Input id="agent-name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude Code" autoFocus />
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="agent-id">Id</Label>
                <Input
                  id="agent-id"
                  value={effectiveId}
                  onChange={(e) => {
                    setIdTouched(true)
                    setId(e.target.value)
                  }}
                  placeholder="claude_code"
                  className="font-mono"
                />
                <p className="text-xs text-muted-foreground">Grants in policy.yaml are keyed by this id.</p>
              </div>
              {existing && (
                <p className="flex items-start gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-2 text-xs text-warn-fg">
                  <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
                  {existing.name} is already connected. Continuing rotates its token: the old one stops working.
                </p>
              )}
              {err && (
                <p role="alert" className="text-xs text-bad-fg">
                  {err}
                </p>
              )}
              <DialogFooter>
                <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
                  Cancel
                </Button>
                <Button type="submit" size="sm" disabled={!effectiveId || busy}>
                  {busy ? <Loader2 className="animate-spin" /> : <KeyRound />}
                  {existing ? "Rotate token" : "Create token"}
                </Button>
              </DialogFooter>
            </form>
          </>
        ) : (
          <ConnectResultView r={result} onDone={() => onOpenChange(false)} />
        )}
      </DialogContent>
    </Dialog>
  )
}

const asText = (v: unknown) => (typeof v === "string" ? v : JSON.stringify(v, null, 2))

function ConnectResultView({ r, onDone }: { r: ConnectResult; onDone: () => void }) {
  const snippets = [
    { key: "claude_code", label: "Claude Code", hint: "Run in a terminal.", text: asText(r.snippets.claude_code) },
    { key: "cursor", label: "Cursor", hint: "Add to ~/.cursor/mcp.json.", text: asText(r.snippets.cursor) },
    {
      key: "claude_desktop",
      label: "Claude Desktop",
      hint: "Add to claude_desktop_config.json, then restart Claude Desktop.",
      text: asText(r.snippets.claude_desktop),
    },
  ]
  const first = snippets.find((s) => s.key === r.id)?.key ?? "claude_code"
  return (
    <>
      <DialogHeader>
        <DialogTitle>{r.name} is connected</DialogTitle>
        <DialogDescription>Copy the token now. memoryd keeps only its hash, so it can't be shown again.</DialogDescription>
      </DialogHeader>
      <div className="space-y-1.5">
        <Label>Token</Label>
        <div className="flex items-center gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-2">
          <code className="min-w-0 flex-1 font-mono text-xs break-all">{r.token}</code>
          <CopyButton text={r.token} ariaLabel="Copy the token" />
        </div>
      </div>
      <Tabs defaultValue={first} className="min-w-0">
        <TabsList className="h-8">
          {snippets.map((s) => (
            <TabsTrigger key={s.key} value={s.key} className="text-xs">
              {s.label}
            </TabsTrigger>
          ))}
        </TabsList>
        {snippets.map((s) => (
          <TabsContent key={s.key} value={s.key} className="min-w-0 space-y-1.5">
            <div className="flex items-center justify-between text-xs text-muted-foreground">
              <span>{s.hint}</span>
              <CopyButton text={s.text} ariaLabel={`Copy the ${s.label} snippet`} />
            </div>
            <pre className="max-h-56 overflow-auto rounded-md bg-zinc-950 p-3 font-mono text-xs leading-relaxed break-all whitespace-pre-wrap text-zinc-50">
              {s.text}
            </pre>
          </TabsContent>
        ))}
      </Tabs>
      <DialogFooter>
        <Button size="sm" onClick={onDone}>
          Done
        </Button>
      </DialogFooter>
    </>
  )
}

