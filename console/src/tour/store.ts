// The guided demo's open/step state. Kept apart from the overlay so the console can offer and start the demo
// without loading the demo's code until it is used.
//
// Two tracks: the main path (one story, in order) and "More" (shorter use cases, each on its own). The presenter
// notes are hidden until shown (the Notes button or the P key) and that choice is remembered for this window only.
import { useSyncExternalStore } from "react"

export type Track = "main" | "more"
export type TourState = { open: boolean; track: Track; index: number; epoch: number; notes: boolean }

const NOTES_KEY = "memorylayer.tour.notes"

function readNotes(): boolean {
  try {
    return typeof window !== "undefined" && window.sessionStorage.getItem(NOTES_KEY) === "1"
  } catch {
    return false
  }
}

let state: TourState = { open: false, track: "main", index: 0, epoch: 0, notes: readNotes() }
const listeners = new Set<() => void>()
const set = (next: Partial<TourState>) => {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}

export const tour = {
  /** From the first step of the main path, with a new id, so the run starts clean (the first step resets the sandbox). */
  start: () => set({ open: true, track: "main", index: 0, epoch: Date.now() }),
  stop: () => set({ open: false }),
  /** The overlay keeps the index inside its list of steps. */
  go: (index: number, track: Track = state.track) => set({ index: Math.max(0, index), track }),
  /** Presenter notes: hidden by default, remembered for this window (sessionStorage). */
  toggleNotes: () => {
    const notes = !state.notes
    try {
      window.sessionStorage.setItem(NOTES_KEY, notes ? "1" : "0")
    } catch {
      /* private mode: the choice lasts until the page reloads */
    }
    set({ notes })
  },
}

function subscribe(cb: () => void) {
  listeners.add(cb)
  return () => {
    listeners.delete(cb)
  }
}

export function useTour(): TourState {
  return useSyncExternalStore(subscribe, () => state, () => state)
}
