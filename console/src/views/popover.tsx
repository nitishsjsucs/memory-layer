import { useState } from "react"
import { ArrowUpRight, Inbox, ReceiptText } from "lucide-react"
import { api, TRANSPORT, type Receipt } from "@/lib/api"
import { useConnection, usePending } from "@/lib/app-data"
import { useAsync } from "@/lib/hooks"
import { openConsole } from "@/lib/tauri"
import { Button } from "@/components/ui/button"
import { EmptyState, SectionLabel } from "@/components/bits"
import { ConsentCard } from "@/components/consent-card"
import { CompactReceipt, ReceiptSheet } from "@/components/receipt-detail"
import { ErrorBlock, LoadingRows, StaleNote } from "@/components/states"
import { ConnectionBanner, PauseControl, PolicyBanner, StatusLine } from "@/components/status"
import { Logo } from "@/components/logo"

/** Menu-bar popover, designed for a 360×520 window. */
export function PopoverView() {
  // In a normal browser tab, frame it at its real size so it reads like the menu-bar window.
  const framed = TRANSPORT !== "tauri"
  return framed ? (
    <div className="grid min-h-full place-items-center bg-muted/50 p-6">
      <div className="h-[520px] w-[360px] overflow-hidden rounded-xl border bg-background shadow-xl">
        <Popover />
      </div>
    </div>
  ) : (
    <div className="h-screen w-screen overflow-hidden bg-background">
      <Popover />
    </div>
  )
}

function Popover() {
  const { online, error } = useConnection()
  const pending = usePending()
  const [open, setOpen] = useState<Receipt | null>(null)
  const receipts = useAsync(() => api.receipts({ limit: 5 }).then((d) => d.receipts), [], { enabled: online, refreshOn: ["receipt"] })
  const waiting = pending.data ?? []

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center gap-2.5 border-b px-3 py-2.5">
        <Logo className="size-7" />
        <div className="min-w-0 flex-1">
          <h1 className="text-[13px] leading-tight font-semibold">Memory Layer</h1>
          <StatusLine className="text-xs" />
        </div>
        <PauseControl size="xs" />
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
        <ConnectionBanner compact />
        <PolicyBanner compact />

        {waiting.length > 0 && (
          <section className="space-y-2" aria-label="Needs you">
            <SectionLabel right={<span className="text-warn-fg">{waiting.length} waiting</span>}>Needs you</SectionLabel>
            <StaleNote state={pending} />
            {waiting.map((c) => (
              <ConsentCard key={c.id} consent={c} compact />
            ))}
          </section>
        )}

        {online && pending.error && !pending.data && (
          <ErrorBlock title="Couldn't load consent requests" error={pending.error} className="py-4" />
        )}

        {online && pending.data && waiting.length === 0 && (
          <div className="flex items-center gap-2 rounded-lg border border-dashed px-3 py-2.5 text-xs text-muted-foreground">
            <Inbox className="size-3.5" aria-hidden />
            No agent is waiting for you.
          </div>
        )}

        {!error && (
          <section className="space-y-1" aria-label="Latest receipts">
            <SectionLabel right={<StaleNote state={receipts} />}>Latest receipts</SectionLabel>
            {receipts.loading && !receipts.data ? (
              <LoadingRows rows={3} className="p-0" label="Loading receipts" />
            ) : receipts.error && !receipts.data ? (
              <ErrorBlock title="Couldn't load receipts" error={receipts.error} onRetry={receipts.reload} className="py-4" />
            ) : receipts.data?.length === 0 ? (
              <EmptyState icon={ReceiptText} title="No receipts yet" className="py-5">
                Every agent request will leave one here.
              </EmptyState>
            ) : (
              <div className="-mx-1">
                {receipts.data?.map((r) => (
                  <CompactReceipt key={r.seq} r={r} onClick={() => setOpen(r)} />
                ))}
              </div>
            )}
          </section>
        )}
      </div>

      <footer className="border-t p-2.5">
        <Button className="w-full" size="sm" onClick={() => void openConsole()}>
          Open console
          <ArrowUpRight />
        </Button>
      </footer>
      <ReceiptSheet receipt={open} onOpenChange={(o) => !o && setOpen(null)} />
    </div>
  )
}
