import { useState } from "react"
import { api } from "@/lib/api"
import { runAction } from "@/lib/app-data"
import { purposeLabel } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { ConfirmDialog } from "./confirm"

/** "End now" for an approved temporary grant. Asks first, everywhere it appears. */
export function EndAccessButton({
  consentId,
  agentName,
  purpose,
  variant = "outline",
  className,
}: {
  consentId: string
  agentName: string
  purpose: string
  variant?: "outline" | "ghost"
  className?: string
}) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <Button
        size="xs"
        variant={variant}
        className={className}
        onClick={() => setOpen(true)}
        aria-label={`End ${agentName}'s temporary access for ${purposeLabel(purpose)}`}
      >
        End now
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title={`End ${agentName}'s access for ${purposeLabel(purpose)}?`}
        confirmLabel="End access"
        cancelLabel="Keep it"
        onConfirm={() => void runAction(() => api.revokeConsent(consentId), `${agentName}: temporary access ended`)}
      >
        <p>The temporary grant stops immediately. {agentName} will have to ask again.</p>
      </ConfirmDialog>
    </>
  )
}
