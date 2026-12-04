// The scan: read what pinned teammates put in the space, apply withdrawals, and say which files were refused and why.
import { useState } from "react"
import { CircleAlert, FlaskConical, Loader2, RefreshCw, UserPlus } from "lucide-react"
import { api, type ScanReport, type TeamOverview } from "@/lib/api"
import { runAction, useAppState, useConnection } from "@/lib/app-data"
import { fmtWhenDay } from "@/lib/format"
import { href } from "@/lib/hooks"
import { invalidate } from "@/lib/live"
import { Button } from "@/components/ui/button"
import { Panel, plural } from "./bits"

const CODE_LABEL: Record<string, string> = {
  unreadable: "Unreadable",
  malformed: "Not in the right shape",
  wrong_place: "In the wrong place",
  unpinned: "Author not pinned",
  bad_signature: "Signature does not verify",
  rollback: "An older version",
  conflict: "A conflicting copy",
  no_key: "Not sealed for you",
  bad_key: "Key does not match",
  bad_body: "Cannot be opened",
  mismatch: "Contents do not match the header",
  withdrawn: "Withdrawn by its author",
}

export function ScanPanel({ o, onScanned }: { o: TeamOverview; onScanned: () => void }) {
  const { online } = useConnection()
  const demo = useAppState((s) => !!s.status?.demo)
  const [busy, setBusy] = useState(false)
  const scan = async () => {
    setBusy(true)
    await runAction(
      () => api.teamScan(),
      (r) => (r.added || r.updated || r.removed ? `Scanned: ${r.added} new, ${r.updated} updated, ${r.removed} removed` : "Scanned: nothing new"),
    )
    setBusy(false)
    onScanned()
    invalidate("team")
  }
  return (
    <Panel
      id="team-scan"
      title="Scan the space"
      description="Reads new items from the members you pinned, checks each one's signature and seal, and removes what its author withdrew. Nothing of yours is sent."
      actions={
        <Button size="sm" onClick={scan} disabled={!online || busy}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <RefreshCw aria-hidden />} Scan now
        </Button>
      }
    >
      {o.last_scan ? <LastScan r={o.last_scan} /> : <p className="text-xs text-muted-foreground">No scan since memoryd started. Press Scan now.</p>}
      {demo && <SampleTeammates />}
    </Panel>
  )
}

function LastScan({ r }: { r: ScanReport }) {
  return (
    <div className="space-y-2 text-[12.5px]" aria-live="polite">
      <p>
        Last scan {fmtWhenDay(r.at)}: {r.added} new, {r.updated} updated, {r.removed} removed
        {r.rejected ? `, ${plural(r.rejected, "file")} refused` : ""}.
      </p>
      {r.spaces.map((s) => (
        <div key={s.space} className="space-y-1.5">
          {r.spaces.length > 1 && <p className="text-xs font-medium">{s.name}</p>}
          {s.error && (
            <p className="flex items-start gap-1.5 text-xs text-warn-fg">
              <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {s.error}
            </p>
          )}
          {s.new_members.length > 0 && (
            <p className="flex items-start gap-1.5 text-xs">
              <UserPlus className="mt-px size-3.5 shrink-0 text-muted-foreground" aria-hidden />
              <span>
                New in the space, not pinned: {s.new_members.map((m) => m.name).join(", ")}. Compare their fingerprints under{" "}
                <a href={href("/team", { tab: "members" })} className="item-link underline">
                  Members
                </a>{" "}
                before you pin them.
              </span>
            </p>
          )}
          {s.changed_cards.length > 0 && (
            <p className="flex items-start gap-1.5 text-xs text-warn-fg">
              <CircleAlert className="mt-px size-3.5 shrink-0" aria-hidden />
              <span>
                {plural(s.changed_cards.length, "member")} signed a new card. Compare the new fingerprint under{" "}
                <a href={href("/team", { tab: "members" })} className="item-link underline">
                  Members
                </a>{" "}
                and pin again.
              </span>
            </p>
          )}
          {s.rejected.length > 0 && (
            <details className="rounded-md border px-2.5 py-1.5 text-xs">
              <summary className="cursor-pointer font-medium">
                {plural(s.rejected.length, "file")} refused, with the reason
              </summary>
              <ul className="mt-1.5 space-y-1">
                {s.rejected.map((x) => (
                  <li key={x.file} className="grid grid-cols-1 gap-0.5 @xl/main:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] @xl/main:gap-3">
                    <code className="font-mono break-all text-muted-foreground">{x.file}</code>
                    <span>
                      <b className="font-medium">{CODE_LABEL[x.code] ?? x.code}:</b> {x.reason}
                    </span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ))}
    </div>
  )
}

/** Sandbox only: the invented teammates act, so the demo can show a new item arriving and a withdrawal. */
function SampleTeammates() {
  const [busy, setBusy] = useState(false)
  const act = async (fn: () => Promise<unknown>, done: string) => {
    setBusy(true)
    await runAction(fn, done)
    setBusy(false)
  }
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 border-t pt-3 text-xs text-muted-foreground">
      <FlaskConical className="size-3.5" aria-hidden />
      <span>Sample teammates (sandbox):</span>
      <Button size="xs" variant="outline" disabled={busy} onClick={() => act(() => api.demoTeamPublish(), "A teammate published an item. Press Scan now to see it.")}>
        A teammate publishes a new item
      </Button>
      <Button size="xs" variant="outline" disabled={busy} onClick={() => act(() => api.demoTeamWithdraw(), "A teammate withdrew an item. Press Scan now to see it go.")}>
        A teammate withdraws an item
      </Button>
      <span>Then press Scan now.</span>
    </div>
  )
}
