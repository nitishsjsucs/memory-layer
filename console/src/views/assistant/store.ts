// The assistant panel's own state: open or closed, its width (remembered on this Mac), and which conversation it shows.
// Kept outside React so the header button, the keyboard shortcut and the panel share it.
// Open or closed is remembered for this window session only (sessionStorage): a reload keeps the panel as the owner
// left it, but a new window starts with it closed, so it never covers a screen the owner opened on its own.
import { useSyncExternalStore } from "react"

export const MIN_WIDTH = 340
export const MAX_WIDTH = 560
const DEFAULT_WIDTH = MIN_WIDTH // opens narrow, so the screen beside it keeps its room
const KEY = "memorylayer.assistant."

export interface PanelState {
  open: boolean
  width: number
  /** The conversation shown; null for a new one. */
  chatId: string | null
  /** The list of conversations instead of one. */
  list: boolean
  /** Bumped to ask the composer to take focus (opening, a new conversation). */
  focus: number
}

/** Where each key is kept: the open state for this window session only, the rest on this Mac. */
function storage(k: string): Storage {
  return k === "open" ? window.sessionStorage : window.localStorage
}

function read(k: string): string | null {
  try {
    return storage(k).getItem(KEY + k)
  } catch {
    return null
  }
}

function write(k: string, v: string): void {
  try {
    storage(k).setItem(KEY + k, v)
  } catch {
    /* private mode: the panel still works, it just forgets */
  }
}

export function clampWidth(n: number): number {
  return Math.round(Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Number.isFinite(n) ? n : DEFAULT_WIDTH)))
}

let state: PanelState =
  typeof window === "undefined"
    ? { open: false, width: DEFAULT_WIDTH, chatId: null, list: false, focus: 0 }
    : {
        open: read("open") === "1",
        width: clampWidth(Number(read("width") ?? DEFAULT_WIDTH)),
        chatId: read("chat") || null,
        list: false,
        focus: 0,
      }
const listeners = new Set<() => void>()

function set(patch: Partial<PanelState>) {
  state = { ...state, ...patch }
  if ("open" in patch) write("open", state.open ? "1" : "0")
  if ("width" in patch) write("width", String(state.width))
  if ("chatId" in patch) write("chat", state.chatId ?? "")
  listeners.forEach((l) => l())
}

function subscribe(cb: () => void) {
  listeners.add(cb)
  return () => {
    listeners.delete(cb)
  }
}

const get = () => state

export function usePanel(): PanelState {
  return useSyncExternalStore(subscribe, get, get)
}

export const panel = {
  open: () => set({ open: true, focus: state.focus + 1 }),
  close: () => set({ open: false }),
  toggle: () => (state.open ? panel.close() : panel.open()),
  setWidth: (n: number) => set({ width: clampWidth(n) }),
  /** Show one conversation (null: a new one). */
  show: (chatId: string | null) => set({ open: true, chatId: chatId || null, list: false, focus: state.focus + 1 }),
  showList: (list: boolean) => set({ list }),
  /** The state now, for code outside React (the guided demo closes the panel only if it opened it). */
  current: (): PanelState => state,
}
