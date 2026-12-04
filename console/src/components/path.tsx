// A folder or file path, short enough to read on one line: the home folder as `~`, the middle shortened, the whole path
// on hover (and for screen readers), and a button that copies it. Every screen that shows a path uses this one.
import { CopyButton } from "@/components/bits"
import { cn } from "@/lib/utils"

/** The console is not told the home folder; on a Mac it is always /Users/<name> (and /home/<name> on Linux). */
const HOME = /^(\/Users\/[^/]+|\/home\/[^/]+)(?=\/|$)/

export function tildePath(path: string): string {
  return path.replace(HOME, "~")
}

/**
 * `path` with the home folder as `~`, and when it is longer than `max` characters, its middle folders replaced by `…`:
 * the first folder (or two after `~`) and the last two stay, because those say where it is and what it is.
 */
export function shortPath(path: string, max = 44): string {
  const p = tildePath(path)
  if (p.length <= max) return p
  const parts = p.split("/")
  const lead = parts[0] === "" ? 2 : parts[0] === "~" ? 2 : 1 // "/Volumes", "~/.memorylayer", "relative"
  for (const tail of [2, 1]) {
    if (parts.length <= lead + tail) continue
    const s = [...parts.slice(0, lead), "…", ...parts.slice(-tail)].join("/")
    if (s.length <= max || tail === 1) return s
  }
  return p
}

export function PathText({
  path,
  max,
  copy = true,
  className,
}: {
  path: string
  /** Characters before the middle is shortened. */
  max?: number
  /** A copy button beside it (default on). */
  copy?: boolean
  className?: string
}) {
  const short = shortPath(path, max)
  return (
    <span className={cn("inline-flex max-w-full min-w-0 items-center gap-0.5 align-middle", className)}>
      <code className="min-w-0 truncate font-mono text-xs" title={path}>
        <span aria-hidden>{short}</span>
        <span className="sr-only">{path}</span>
      </code>
      {copy && <CopyButton text={path} label="Copy the full path" iconOnly className="shrink-0 text-muted-foreground" />}
    </span>
  )
}
