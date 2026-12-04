// Members: everyone whose card is in the space, and whom you pinned. Pinning is trusting a person after comparing
// their fingerprint; there are no roles.
import { useState } from "react"
import { CircleAlert, Pin, PinOff, Users } from "lucide-react"
import { api, type TeamMember, type TeamSpace } from "@/lib/api"
import { runAction, useConnection } from "@/lib/app-data"
import { useAsync } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { EmptyState, Pill } from "@/components/bits"
import { ConfirmDialog } from "@/components/confirm"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { Fingerprint, Panel, plural } from "./bits"

export function MembersPanel({ spaces }: { spaces: TeamSpace[] }) {
  return (
    <div className="space-y-4">
      {spaces.map((s) => (
        <SpaceMembers key={s.id} space={s} several={spaces.length > 1} />
      ))}
    </div>
  )
}

type Asking = { kind: "pin" | "unpin"; m: TeamMember } | null

function SpaceMembers({ space, several }: { space: TeamSpace; several: boolean }) {
  const { online } = useConnection()
  const d = useAsync(() => api.teamMembers(space.id), [space.id], { enabled: online, refreshOn: ["team"] })
  const [asking, setAsking] = useState<Asking>(null)
  const [busy, setBusy] = useState(false)
  const act = async (a: NonNullable<Asking>) => {
    setBusy(true)
    if (a.kind === "pin") {
      await runAction(
        () => api.pinMember(a.m.member_id, space.id),
        (r) => `Pinned ${a.m.name}${r.rewrapped.length ? `: ${plural(r.rewrapped.length, "item")} of yours re-sealed for them` : ""}`,
      )
    } else {
      await runAction(
        () => api.unpinMember(a.m.member_id, space.id),
        (r) =>
          `Unpinned ${a.m.name}: ${plural(r.removed_from_library, "item")} left your library` +
          (r.suggestions_removed ? `, ${plural(r.suggestions_removed, "suggestion")} deleted` : ""),
      )
    }
    setBusy(false)
    d.reload()
    invalidate("team")
  }
  return (
    <Panel
      id={`team-members-${space.id}`}
      title={several ? `Members of ${space.name}` : "Members"}
      description="Having access to the folder does not make someone a member. You read the items only of people you pinned, and your items are sealed only for them. Each member decides for themselves; there is no admin."
      actions={<StaleNote state={d} />}
    >
      {!d.data ? (
        d.error ? (
          <ErrorBlock title="Couldn't read the members" error={d.error} onRetry={d.reload} />
        ) : (
          <LoadingRows rows={3} label="Loading members" />
        )
      ) : d.data.members.length <= 1 ? (
        <>
          <MemberList members={d.data.members} online={online} busy={busy} onAsk={setAsking} />
          <EmptyState icon={Users} title="Nobody else has joined yet">
            When a teammate joins this folder, their card appears here. Scan to look again.
          </EmptyState>
        </>
      ) : (
        <MemberList members={d.data.members} online={online} busy={busy} onAsk={setAsking} />
      )}
      {d.data && d.data.rejected.length > 0 && (
        <details className="mt-3 rounded-md border px-2.5 py-1.5 text-xs">
          <summary className="cursor-pointer font-medium">{plural(d.data.rejected.length, "card file")} not valid, with the reason</summary>
          <ul className="mt-1.5 space-y-1">
            {d.data.rejected.map((x) => (
              <li key={x.file}>
                <code className="font-mono text-muted-foreground">{x.file}</code>: {x.reason}
              </li>
            ))}
          </ul>
        </details>
      )}
      <ConfirmDialog
        open={asking?.kind === "pin"}
        onOpenChange={(o) => !o && setAsking(null)}
        title={asking ? `${asking.m.pinned ? "Pin again" : "Pin"} ${asking.m.name}?` : ""}
        confirmLabel="The fingerprints match: pin"
        onConfirm={() => asking && void act(asking)}
      >
        {asking && (
          <>
            <p>Compare this fingerprint with the one {asking.m.name} reads to you in person or on a call. Pin only if every group matches.</p>
            <p className="rounded-md bg-muted/60 px-2 py-1.5">
              <Fingerprint value={asking.m.fingerprint} className="text-[13px]" />
            </p>
            <p>
              Pinning means: you read their items on your next scan, and your items in this space are sealed for them too, including what
              you already shared (one receipt lists those items).
            </p>
          </>
        )}
      </ConfirmDialog>
      <ConfirmDialog
        open={asking?.kind === "unpin"}
        onOpenChange={(o) => !o && setAsking(null)}
        title={asking ? `Unpin ${asking.m.name}?` : ""}
        confirmLabel="Unpin"
        destructive
        onConfirm={() => asking && void act(asking)}
      >
        {asking && (
          <>
            <p>
              What it does: their items leave your library, and every suggestion built on one of them is deleted. Your items in this space
              stop being sealed for them.
            </p>
            <p>What it does not undo: anything of yours they already read stays with them.</p>
          </>
        )}
      </ConfirmDialog>
    </Panel>
  )
}

function MemberList({
  members,
  online,
  busy,
  onAsk,
}: {
  members: TeamMember[]
  online: boolean
  busy: boolean
  onAsk: (a: Asking) => void
}) {
  return (
    <ul className="divide-y rounded-lg border" aria-label="Members">
      {members.map((m) => (
        <li key={m.member_id} className="space-y-1.5 px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className="text-[13px] font-medium">
              {m.name}
              {m.me && <span className="ml-1.5 text-xs font-normal text-muted-foreground">(you)</span>}
            </span>
            <Fingerprint value={m.fingerprint} className="min-w-0 flex-1 text-muted-foreground" />
            {!m.me && (
              <Pill tone={m.pinned ? "ok" : "muted"} dot>
                {m.pinned ? "Pinned" : "Not pinned"}
              </Pill>
            )}
            {!m.me &&
              (m.pinned ? (
                <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => onAsk({ kind: "unpin", m })} aria-label={`Unpin ${m.name}`}>
                  <PinOff aria-hidden /> Unpin
                </Button>
              ) : (
                <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => onAsk({ kind: "pin", m })} aria-label={`Pin ${m.name}`}>
                  <Pin aria-hidden /> Pin
                </Button>
              ))}
          </div>
          {m.card_changed && (
            <div className="flex flex-wrap items-center gap-2 rounded-md border border-warn-bd bg-warn-bg px-2.5 py-1.5 text-xs text-warn-fg">
              <CircleAlert className="size-3.5 shrink-0" aria-hidden />
              <span className="min-w-0 flex-1">
                {m.name} signed a new card: compare the new fingerprint and pin again. Until you do, you keep using the card you pinned.
              </span>
              <Button size="xs" variant="outline" disabled={!online || busy} onClick={() => onAsk({ kind: "pin", m })} aria-label={`Pin ${m.name} again`}>
                <Pin aria-hidden /> Pin again
              </Button>
            </div>
          )}
          {m.card_missing && (
            <p className="text-xs text-muted-foreground">Their card is no longer in the folder. You still hold the card you pinned.</p>
          )}
        </li>
      ))}
    </ul>
  )
}
