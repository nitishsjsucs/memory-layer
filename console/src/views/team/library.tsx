// The library: what pinned teammates shared, grouped under the one of your workflows each is the same job as.
import { useMemo, useState } from "react"
import { BookmarkCheck, BookmarkPlus, ChevronDown, ChevronRight, GitCompareArrows, Library, Search } from "lucide-react"
import { api, type LibraryItem } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhenDay } from "@/lib/format"
import { href, useAsync, useDebounced } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import { EmptyState, Pill, SectionLabel } from "@/components/bits"
import { ErrorBlock, LoadingBlock, LoadingRows, StaleNote } from "@/components/states"
import { kindOf, Panel, plural, VERIFIED_NOTE } from "./bits"

type Kind = "all" | "workflow" | "skill" | "note"

export function LibraryPanel() {
  const { online } = useConnection()
  const [kind, setKind] = useState<Kind>("all")
  const [text, setText] = useState("")
  const q = useDebounced(text.trim(), 300)
  const d = useAsync(() => api.teamLibrary({ kind: kind === "all" ? undefined : kind, q: q || undefined }), [kind, q], {
    enabled: online,
    refreshOn: ["team", "catalog"],
  })
  const items = useMemo(() => (d.data?.items ?? []).filter((i) => !i.own), [d.data])
  const groups = useMemo(() => {
    const wfs = d.data?.workflows ?? []
    const out = wfs
      .map((w) => ({ id: w.id, title: w.title, items: items.filter((i) => i.match?.workflow_id === w.id) }))
      .filter((g) => g.items.length > 0)
    const known = new Set(out.map((g) => g.id))
    const rest = items.filter((i) => !i.match || !known.has(i.match.workflow_id))
    return { out, rest }
  }, [d.data, items])

  return (
    <Panel
      id="team-library"
      title="Library"
      description={
        <>
          What the teammates you pinned shared, read from your own copies on this Mac. A teammate's item never enters your own workflows: it
          stays here until its author withdraws it or you unpin them.
        </>
      }
      actions={<StaleNote state={d} />}
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <ToggleGroup type="single" size="sm" variant="outline" value={kind} onValueChange={(v) => v && setKind(v as Kind)} aria-label="Kind of item">
          {(["all", "workflow", "skill", "note"] as const).map((k) => (
            <ToggleGroupItem key={k} value={k} className="h-7 px-2.5 text-xs">
              {k === "all" ? "Everything" : k === "workflow" ? "Workflows" : k === "skill" ? "Skills" : "Notes"}
            </ToggleGroupItem>
          ))}
        </ToggleGroup>
        <div className="relative">
          <Search className="pointer-events-none absolute top-1/2 left-2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Find words in items" aria-label="Find words in items" className="h-7 w-56 pl-7 text-xs" />
        </div>
      </div>
      {!d.data ? (
        d.error ? (
          <ErrorBlock title="Couldn't read the library" error={d.error} onRetry={d.reload} />
        ) : (
          <LoadingRows rows={3} label="Loading the library" />
        )
      ) : items.length === 0 ? (
        <EmptyState icon={Library} title={q || kind !== "all" ? "Nothing matches" : "Nothing shared with you yet"}>
          {q || kind !== "all"
            ? "Try other words or another kind."
            : "When a teammate you pinned shares a workflow, a skill draft or a note, it appears here after a scan."}
        </EmptyState>
      ) : (
        <div className="space-y-4">
          {groups.out.map((g) => (
            <div key={g.id} className="space-y-1.5">
              <SectionLabel>
                Same job as your “{g.title}”
              </SectionLabel>
              <ItemList items={g.items} />
            </div>
          ))}
          {groups.rest.length > 0 && (
            <div className="space-y-1.5">
              <SectionLabel>{groups.out.length ? "Other items" : "Items"}</SectionLabel>
              <ItemList items={groups.rest} />
            </div>
          )}
        </div>
      )}
    </Panel>
  )
}

function ItemList({ items }: { items: LibraryItem[] }) {
  return (
    <ul className="divide-y rounded-lg border">
      {items.map((i) => (
        <LibraryRow key={i.id} i={i} />
      ))}
    </ul>
  )
}

function LibraryRow({ i }: { i: LibraryItem }) {
  const { online } = useConnection()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const k = kindOf(i.kind)
  const Icon = k.icon
  const keep = async () => {
    setBusy(true)
    await runAction(() => api.keepTeamSkill(i.id, !i.kept), i.kept ? "No longer kept as a draft" : "Kept as a draft. It is never installed.")
    setBusy(false)
    invalidate("team")
  }
  return (
    <li className="px-3 py-2.5">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1.5">
        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <div className="min-w-0 flex-1 space-y-0.5">
          <p className="text-[13px] font-medium">{i.title}</p>
          <p className="text-xs text-muted-foreground">
            {k.label} by <span className="text-foreground">{i.author_name ?? i.author.slice(0, 8)}</span> · shared {fmtWhenDay(i.created)}
            {i.version > 1 && ` · version ${i.version}`}
            {i.project && ` · project ${i.project}`}
            {i.edited && " · edited by the author before sharing"}
          </p>
          {i.kind !== "note" && <p className="text-xs text-muted-foreground">{i.verification ?? VERIFIED_NOTE}</p>}
          {i.kind === "skill" && (
            <p className="text-xs text-muted-foreground">
              A draft: never installed. {i.kept ? "You kept it; it" : "It"} goes when its author withdraws it or you unpin them.
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {i.kind === "skill" && i.kept && <Pill tone="ok">Kept</Pill>}
          <Button size="xs" variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-controls={`team-item-${i.id}`}>
            {open ? <ChevronDown aria-hidden /> : <ChevronRight aria-hidden />} Read
          </Button>
          {i.kind === "workflow" && (
            <Button size="xs" variant="outline" asChild>
              <a href={href("/team", { tab: "compare", item: i.id, workflow: i.match?.workflow_id ?? null })}>
                <GitCompareArrows aria-hidden /> Compare with yours
              </a>
            </Button>
          )}
          {i.kind === "skill" && (
            <Button size="xs" variant="outline" disabled={!online || busy} aria-pressed={!!i.kept} onClick={keep}>
              {i.kept ? <BookmarkCheck aria-hidden /> : <BookmarkPlus aria-hidden />} {i.kept ? "Kept as a draft" : "Keep as a draft"}
            </Button>
          )}
        </div>
      </div>
      {open && <ItemBody id={i.id} />}
    </li>
  )
}

function ItemBody({ id }: { id: string }) {
  const { online } = useConnection()
  const d = useAsync(() => api.teamItem(id), [id], { enabled: online, refreshOn: ["team"] })
  return (
    <div id={`team-item-${id}`} className="mt-2">
      {!d.data ? (
        d.error ? (
          <ErrorBlock title="Couldn't open this item" error={d.error} onRetry={d.reload} className="py-4" />
        ) : (
          <LoadingBlock label="Opening…" className="py-4" />
        )
      ) : (
        <>
          <pre className="max-h-96 overflow-auto rounded-md bg-muted/60 p-3 font-sans text-xs leading-relaxed whitespace-pre-wrap">{d.data.rendering}</pre>
          <p className="mt-1 text-xs text-muted-foreground">
            {plural(d.data.size ?? 0, "byte")} · received {fmtWhenDay(d.data.received)}. A teammate's text, shown as they shared it.
          </p>
        </>
      )}
    </div>
  )
}
