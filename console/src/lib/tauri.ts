// Guards for Tauri-only calls. In a plain browser every helper here is a no-op, and the
// @tauri-apps/api modules are only imported lazily so the browser build never touches them.

export function isTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window
}

export async function tauriInvoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri()) throw new Error(`Tauri command "${cmd}" is not available in the browser`)
  const { invoke } = await import("@tauri-apps/api/core")
  return invoke<T>(cmd, args)
}

/** "Open console": shows the main window in Tauri; in the browser it routes to the console. */
export async function openConsole(): Promise<void> {
  if (isTauri()) {
    await tauriInvoke("show_main")
    return
  }
  window.location.hash = "#/"
}

/** Hides the popover window (Tauri only). */
export async function hidePopover(): Promise<void> {
  if (isTauri()) await tauriInvoke("hide_popover")
}
