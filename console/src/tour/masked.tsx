import type { ReactNode } from "react"

const MASK = /\[(EMAIL|PHONE|API_KEY|CARD)\]/g

/** Text with masked values ([EMAIL], [API_KEY], …) shown as chips. */
export function Masked({ text }: { text: string }) {
  const parts: ReactNode[] = []
  let last = 0
  for (const m of text.matchAll(MASK)) {
    if (m.index! > last) parts.push(text.slice(last, m.index))
    parts.push(
      <span key={m.index} className="mx-0.5 rounded bg-warn-bg px-1 py-px font-mono text-[10.5px] font-semibold text-warn-fg ring-1 ring-warn-bd">
        {m[1]}
      </span>,
    )
    last = m.index! + m[0].length
  }
  parts.push(text.slice(last))
  return <>{parts}</>
}
