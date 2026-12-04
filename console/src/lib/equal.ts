// Structural sharing for JSON answers: a refetch that returns the same data keeps the same objects, so React skips
// every component that receives them, and memoised rows redraw only for the items that really changed.

type Json = unknown

function isPlainObject(v: Json): v is Record<string, Json> {
  if (v === null || typeof v !== "object" || Array.isArray(v)) return false
  const proto = Object.getPrototypeOf(v)
  return proto === Object.prototype || proto === null
}

/** An item's identity across answers: memoryd's `id`, or `seq` for receipts. */
function keyOf(v: Json): string | number | undefined {
  if (!isPlainObject(v)) return undefined
  const k = v.id ?? v.seq
  return typeof k === "string" || typeof k === "number" ? k : undefined
}

/** Previous items by key, when every item has a distinct one (so a new moment at the top doesn't unshare the rest). */
function byKey(list: Json[]): Map<string | number, Json> | null {
  if (!list.length) return null
  const m = new Map<string | number, Json>()
  for (const x of list) {
    const k = keyOf(x)
    if (k === undefined || m.has(k)) return null
    m.set(k, x)
  }
  return m
}

/**
 * Returns `prev` when `next` is deeply equal to it. Otherwise returns `next`, with every part that is deeply equal to
 * the matching part of `prev` replaced by that part of `prev`.
 */
export function replaceEqualDeep<T>(prev: Json, next: T): T {
  if (Object.is(prev, next)) return prev as T
  if (Array.isArray(prev) && Array.isArray(next)) {
    const keyed = byKey(prev)
    let same = prev.length === next.length
    const out = next.map((n, i) => {
      const k = keyed ? keyOf(n) : undefined
      const p = keyed ? (k === undefined ? undefined : keyed.get(k)) : prev[i]
      const r = p === undefined ? n : replaceEqualDeep(p, n)
      if (r !== prev[i]) same = false
      return r
    })
    return (same ? prev : out) as T
  }
  if (isPlainObject(prev) && isPlainObject(next)) {
    const keys = Object.keys(next)
    let same = keys.length === Object.keys(prev).length
    const out: Record<string, Json> = {}
    for (const k of keys) {
      const r = replaceEqualDeep(prev[k], next[k])
      out[k] = r
      if (r !== prev[k] || !(k in prev)) same = false
    }
    return (same ? prev : out) as T
  }
  return next
}

/** Same keys with the same values (by Object.is). For selector results built from several fields. */
export function shallowEqual(a: Json, b: Json): boolean {
  if (Object.is(a, b)) return true
  if (!isPlainObject(a) || !isPlainObject(b)) return false
  const ka = Object.keys(a)
  if (ka.length !== Object.keys(b).length) return false
  return ka.every((k) => k in b && Object.is(a[k], b[k]))
}
