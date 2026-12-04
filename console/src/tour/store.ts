// The guided demo's open/step state. Kept apart from the overlay so the console can offer and start the demo
// without loading the demo's code until it is used.
import { useSyncExternalStore } from "react"

export type TourState = { open: boolean; index: number; epoch: number }

let state: TourState = { open: false, index: 0, epoch: 0 }
const listeners = new Set<() => void>()
const set = (next: Partial<TourState>) => {
  state = { ...state, ...next }
  listeners.forEach((l) => l())
}

export const tour = {
  start: () => set({ open: true, index: 0, epoch: Date.now() }), // a unique id per run, so each run starts clean
  stop: () => set({ open: false }),
  /** The overlay keeps the index inside its list of steps. */
  go: (index: number) => set({ index: Math.max(0, index) }),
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
