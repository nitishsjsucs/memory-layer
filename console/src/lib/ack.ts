// Things the owner has acknowledged once on this Mac, kept in the console's local storage (never sent to memoryd).

export type Ack = "workflow-agents-send"

const PREFIX = "memorylayer.ack."

export function hasAck(a: Ack): boolean {
  try {
    return window.localStorage.getItem(PREFIX + a) !== null
  } catch {
    return false
  }
}

export function setAck(a: Ack): void {
  try {
    window.localStorage.setItem(PREFIX + a, new Date().toISOString())
  } catch {
    // Storage unavailable: the owner is simply asked again next time.
  }
}
