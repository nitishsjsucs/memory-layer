import { useRoute } from "@/lib/hooks"
import { ConsoleLayout, type Section } from "@/views/console-layout"
import { PopoverView } from "@/views/popover"
import { MemoryView } from "@/views/memory/memory-view"
import { AgentsView } from "@/views/agents"
import { ReceiptsView } from "@/views/receipts"
import { ConsentView } from "@/views/consent"
import { WorkflowsView } from "@/views/workflows"
import { TourOverlay, tour } from "@/tour/tour"

// http://127.0.0.1:5173/?tour starts the guided demo on load (sandbox only).
if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("tour")) {
  setTimeout(() => tour.start(), 800)
}

const SECTIONS: Record<string, Section> = {
  "/": "memory",
  "/memory": "memory",
  "/agents": "agents",
  "/receipts": "receipts",
  "/consent": "consent",
  "/workflows": "workflows",
}

export default function App() {
  const { path } = useRoute()
  if (path === "/popover") return <PopoverView />

  const section = SECTIONS[path] ?? "memory"
  return (
    <>
      <ConsoleLayout section={section}>
        {section === "memory" && <MemoryView />}
        {section === "agents" && <AgentsView />}
        {section === "receipts" && <ReceiptsView />}
        {section === "consent" && <ConsentView />}
        {section === "workflows" && <WorkflowsView />}
      </ConsoleLayout>
      <TourOverlay />
    </>
  )
}
