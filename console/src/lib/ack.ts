// Things the owner has acknowledged once on this Mac, kept in the console's local storage (never sent to memoryd).

export type Ack = "workflow-agents-send" | "automate-send" // automate-send: Automate my work's finder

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

/** Notes the owner dismissed on this Mac ("seen"), keyed by what they were about and when it happened. */
export function hasSeen(key: string): boolean {
  try {
    return window.localStorage.getItem(`${PREFIX}seen.${key}`) !== null
  } catch {
    return false
  }
}

export function setSeen(key: string): void {
  try {
    window.localStorage.setItem(`${PREFIX}seen.${key}`, new Date().toISOString())
  } catch {
    // Storage unavailable: the note simply shows again.
  }
}
