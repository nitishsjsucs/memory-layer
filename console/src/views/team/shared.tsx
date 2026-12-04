// What you shared: each item you sealed for your team, who it is sealed for, whether its source changed since, and
// the two things you can do about it: share again or withdraw.
import { useState } from "react"
import { CircleAlert, Lock, Share2, Undo2 } from "lucide-react"
import { api, type SharedItem, type TeamOverview } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { fmtWhenDay } from "@/lib/format"
import { href, useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { EmptyState, Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { kindOf, Panel, plural } from "./bits"
import { ShareDialog } from "./share-dialog"

export function SharedPanel({ o }: { o: TeamOverview }) {
  const { online } = useConnection()
  const d = useAsync(() => api.teamShared(), [], { enabled: online, refreshOn: ["team", "catalog"] })
  const spaceName = (id: string) => o.spaces.find((s) => s.id === id)?.name ?? id
  return (
    <Panel
      id="team-shared"
      title="What you shared"
      description="Each item is sealed for you and the teammates you pinned in its space. Teammates keep the version you shared until you share it again."
      actions={<StaleNote state={d} />}
    >
      {!d.data ? (
        d.error ? (
          <ErrorBlock title="Couldn't read what you shared" error={d.error} onRetry={d.reload} />
        ) : (
          <LoadingRows rows={3} label="Loading what you shared" />
        )
      ) : d.data.items.length === 0 ? (
        <EmptyState icon={Share2} title="You haven't shared anything yet">
          Open one of your reviewed workflows under <a className="underline underline-offset-2" href={href("/workflows")}>Workflows</a> and
          press Share with your team. You see exactly what will be sealed before anything leaves this Mac.
        </EmptyState>
      ) : (
        <ul className="divide-y rounded-lg border">
          {d.data.items.map((i) => (
            <SharedRow key={i.id} i={i} o={o} spaceName={o.spaces.length > 1 ? spaceName(i.space) : null} online={online} />
          ))}
        </ul>
      )}
    </Panel>
  )
}

function SharedRow({ i, o, spaceName, online }: { i: SharedItem; o: TeamOverview; spaceName: string | null; online: boolean }) {
  const [sharing, setSharing] = useState(false)
  const [withdrawing, setWithdrawing] = useState(false)
  const [busy, setBusy] = useState(false)
  const k = kindOf(i.kind)
  const Icon = k.icon
  const title = i.title ?? i.source_title ?? "Untitled"
  const src = i.source
  const canShareAgain = (src?.kind === "workflow" || src?.kind === "skill") && !!src.id && i.change?.reason !== "gone"
  const withdraw = async () => {
    setBusy(true)
    await runAction(
      () => api.withdrawShared(i.id),
      (r) =>
        (r.folder_written
          ? "Withdrawn. Each teammate's Memory Layer deletes its copy on its next scan"
          : `Withdrawn on this Mac, but the space folder could not be written${r.error ? ` (${r.error})` : ""}. Try again when it is reachable`) +
        (r.receipt_id != null ? `. Receipt #${r.receipt_id}` : ""),
    )
    setBusy(false)
    invalidate("team")
  }
  return (
    <li className="space-y-1.5 px-3 py-2.5">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-1.5">
        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-hidden />
        <div className="min-w-0 flex-1 space-y-0.5">
          <p className="text-[13px] font-medium">{title}</p>
          <p className="text-xs text-muted-foreground">
            {k.label} · version {i.version}
            {i.source_title && <> · from your “{i.source_title}”</>}
            {spaceName && ` · in ${spaceName}`}
          </p>
          <p className="text-xs text-muted-foreground">
            Shared {fmtWhenDay(i.shared_at)}
            {i.updated_at && i.updated_at !== i.shared_at && ` · updated ${fmtWhenDay(i.updated_at)}`} · {plural(i.size, "byte")}
          </p>
          <p className="flex items-start gap-1.5 text-xs">
            <Lock className="mt-px size-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span>
              {i.recipients.length
                ? `Sealed for you and ${i.recipients.map((r) => r.name).join(", ")}`
                : "Only you until you pin teammates"}
            </span>
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {i.changed_since_shared && (
            <Pill tone="warn" dot>
              Changed since you shared it
            </Pill>
          )}
          {canShareAgain && (
            <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => setSharing(true)}>
              <Share2 aria-hidden /> Share again
            </Button>
          )}
          <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => setWithdrawing(true)} aria-label={`Withdraw ${title}`}>
            <Undo2 aria-hidden /> Withdraw
          </Button>
        </div>
      </div>
      {i.change && (
        <div className="flex items-start gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
          <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
          <div className="space-y-0.5">
            <p>
              <b className="font-medium">Changed since you shared it:</b> {i.change.detail}
            </p>
            {i.change.note && <p>{i.change.note}</p>}
          </div>
        </div>
      )}
      {canShareAgain && src?.id && (
        <ShareDialog
          open={sharing}
          onOpenChange={setSharing}
          source={{ kind: src.kind as "workflow" | "skill", id: src.id }}
          title={i.source_title ?? title}
          space={i.space}
        />
      )}
      <ConfirmDialog
        open={withdrawing}
        onOpenChange={setWithdrawing}
        title={`Withdraw “${title}”?`}
        confirmLabel="Withdraw"
        destructive
        onConfirm={() => void withdraw()}
      >
        <p>
          Memory Layer writes a signed withdrawal into the space and deletes the item and your own copy. Each teammate's Memory Layer deletes
          its copy on its next scan, along with any suggestion built on it.
        </p>
        <p className="rounded-md bg-muted/60 px-2 py-1.5 text-foreground">{o.notice}</p>
      </ConfirmDialog>
    </li>
  )
}
