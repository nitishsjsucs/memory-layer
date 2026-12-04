import { lazy, Suspense } from "react"
import { useRoute } from "@/lib/hooks"
import { tour } from "@/tour/store"

// The popover and the console are separate chunks: the menu-bar window never loads the console's screens or the demo.
const PopoverView = lazy(() => import("@/views/popover").then((m) => ({ default: m.PopoverView })))
const ConsoleApp = lazy(() => import("@/console"))

// http://127.0.0.1:5173/?tour starts the guided demo on load (sandbox only).
if (typeof window !== "undefined" && new URLSearchParams(window.location.search).has("tour")) {
  setTimeout(() => tour.start(), 800)
}

export default function App() {
  const { path } = useRoute()
  return (
    <Suspense
      fallback={
        <div role="status" className="grid h-full place-items-center text-xs text-muted-foreground">
          Loading…
        </div>
      }
    >
      {path === "/popover" ? <PopoverView /> : <ConsoleApp path={path} />}
    </Suspense>
  )
}
