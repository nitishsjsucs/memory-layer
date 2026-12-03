import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import "./index.css"
import App from "./App"
import { AppDataProvider } from "@/lib/app-data"
import { applySystemTheme } from "@/lib/hooks"
import { TooltipProvider } from "@/components/ui/tooltip"
import { Toaster } from "@/components/ui/sonner"

// Follow the OS light/dark setting before the first paint.
applySystemTheme()

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppDataProvider>
      <TooltipProvider delayDuration={300}>
        <App />
        <Toaster position="bottom-right" closeButton />
      </TooltipProvider>
    </AppDataProvider>
  </StrictMode>,
)
