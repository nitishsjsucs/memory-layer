import { useRoute } from "@/lib/hooks"
import { ConsoleLayout, type Section } from "@/views/console-layout"
import { PopoverView } from "@/views/popover"
import { MemoryView } from "@/views/memory/memory-view"
import { AgentsView } from "@/views/agents"
import { ReceiptsView } from "@/views/receipts"
import { ConsentView } from "@/views/consent"

const SECTIONS: Record<string, Section> = {
  "/": "memory",
  "/memory": "memory",
  "/agents": "agents",
  "/receipts": "receipts",
  "/consent": "consent",
}

export default function App() {
  const { path } = useRoute()
  if (path === "/popover") return <PopoverView />

  const section = SECTIONS[path] ?? "memory"
  return (
    <ConsoleLayout section={section}>
      {section === "memory" && <MemoryView />}
      {section === "agents" && <AgentsView />}
      {section === "receipts" && <ReceiptsView />}
      {section === "consent" && <ConsentView />}
    </ConsoleLayout>
  )
}
