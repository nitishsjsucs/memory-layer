// An answer's text, shown safely: paragraphs, lists, **bold**, `code`, and links. Only links into the console (a hash
// path of one of its screens) become links, so a click opens that screen; anything else stays text. No HTML is ever
// rendered from the model's words.
import { Fragment, type ReactNode } from "react"
import { SCREENS } from "@/screens"

const SCREEN_PATHS = new Set(SCREENS.flatMap((s) => [s.path, ...(s.aliases ?? [])]))
const INLINE = /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))/g

/** A link the model wrote, if it points at a console screen: "#/workflows?wf=…", "#/memory?day=…", "#/receipts?seq=…". */
export function consoleHref(target: string): string | null {
  if (!target.startsWith("#/")) return null
  const path = target.slice(1).split("?")[0] || "/"
  return SCREEN_PATHS.has(path) ? target : null
}

function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = []
  let last = 0
  let i = 0
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0
    if (at > last) out.push(text.slice(last, at))
    const tok = m[0]
    const k = `${key}-${i++}`
    if (tok.startsWith("**")) out.push(<strong key={k}>{tok.slice(2, -2)}</strong>)
    else if (tok.startsWith("`")) out.push(<code key={k} className="rounded bg-muted px-1 py-px font-mono text-[0.92em]">{tok.slice(1, -1)}</code>)
    else {
      const close = tok.indexOf("](")
      const label = tok.slice(1, close)
      const to = consoleHref(tok.slice(close + 2, -1))
      out.push(
        to ? (
          <a key={k} href={to} className="font-medium text-primary underline underline-offset-2 hover:no-underline">
            {label}
          </a>
        ) : (
          <Fragment key={k}>{label}</Fragment>
        ),
      )
    }
    last = at + tok.length
  }
  if (last < text.length) out.push(text.slice(last))
  return out
}

type Block = { kind: "p"; lines: string[] } | { kind: "h"; lines: string[] } | { kind: "ul"; items: string[] } | { kind: "ol"; items: string[] }

function blocks(text: string): Block[] {
  const out: Block[] = []
  let cur: Block | null = null
  for (const raw of text.replace(/\r\n/g, "\n").split("\n")) {
    const line = raw.trimEnd()
    const ul = /^\s*[-*•]\s+(.*)$/.exec(line)
    const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line)
    const h = /^#{1,6}\s+(.*)$/.exec(line)
    if (!line.trim()) {
      cur = null
    } else if (ul || ol) {
      const kind = ul ? "ul" : "ol"
      let list: { kind: "ul" | "ol"; items: string[] }
      if (cur && cur.kind === kind) list = cur
      else out.push((list = cur = { kind, items: [] }))
      list.items.push((ul ?? ol)![1])
    } else if (h) {
      out.push({ kind: "h", lines: [h[1]] })
      cur = null
    } else if (cur && (cur.kind === "ul" || cur.kind === "ol") && /^\s{2,}/.test(raw)) {
      cur.items[cur.items.length - 1] += " " + line.trim() // a list item's continuation
    } else {
      if (!cur || cur.kind !== "p") out.push((cur = { kind: "p", lines: [] }))
      cur.lines.push(line)
    }
  }
  return out
}

export function AnswerText({ text, id }: { text: string; id: string }) {
  return (
    <div className="space-y-2 text-[13px] leading-relaxed break-words">
      {blocks(text).map((b, i) => {
        const k = `${id}-${i}`
        if (b.kind === "ul" || b.kind === "ol") {
          const List = b.kind
          return (
            <List key={k} className={b.kind === "ul" ? "list-disc space-y-1 pl-5" : "list-decimal space-y-1 pl-5"}>
              {b.items.map((it, j) => (
                <li key={j}>{inline(it, `${k}-${j}`)}</li>
              ))}
            </List>
          )
        }
        if (b.kind === "h") return <p key={k} className="font-semibold">{inline(b.lines[0], k)}</p>
        return (
          <p key={k}>
            {b.lines.map((l, j) => (
              <Fragment key={j}>
                {j > 0 && <br />}
                {inline(l, `${k}-${j}`)}
              </Fragment>
            ))}
          </p>
        )
      })}
    </div>
  )
}
