// The console window: sidebar, top bar and one screen at a time, each loaded on demand. Loaded only when the window
// is not the menu-bar popover.
import { lazy, Suspense } from "react"
import { ErrorBoundary } from "@/components/error-boundary"
import { LoadingBlock } from "@/components/states"
import { screenFor } from "@/screens"
import { useTour } from "@/tour/store"
import { ConsoleLayout } from "@/views/console-layout"

const TourOverlay = lazy(() => import("@/tour/tour"))

function TourHost() {
  const { open } = useTour()
  if (!open) return null
  return (
    <Suspense fallback={null}>
      <TourOverlay />
    </Suspense>
  )
}

export default function ConsoleApp({ path }: { path: string }) {
  const screen = screenFor(path)
  return (
    <>
      <ConsoleLayout screen={screen}>
        <ErrorBoundary key={screen.id} title={`${screen.label} could not be shown`}>
          <Suspense fallback={<LoadingBlock className="h-full" />}>
            <screen.Component />
          </Suspense>
        </ErrorBoundary>
      </ConsoleLayout>
      <TourHost />
    </>
  )
}
