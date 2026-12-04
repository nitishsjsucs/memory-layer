// How the console reaches memoryd's control API (docs/control-api.md).
//
// Two transports, picked once at start-up:
// - tauri:   invoke("console_auth") -> {base, token}; we call base + path with the bearer header.
// - browser: same-origin `/v1/...`; the Vite dev/preview proxy adds the bearer header, so page code never sees the token.

import { isTauri, tauriInvoke } from "../tauri"

/** `locked`: memoryd's policy file is invalid (423), so the route cannot answer honestly until it is fixed. */
export type ErrorKind = "unreachable" | "unauthorized" | "not_found" | "bad_request" | "locked" | "server"

export class ApiError extends Error {
  status: number
  kind: ErrorKind
  /** Dev proxy only: the token file did not exist when the request was proxied. */
  tokenMissing: boolean
  /** The refusal's typed reason when memoryd sends one (`policy_invalid`, `paused`, `access_ended`, …). */
  code: string | null

  constructor(status: number, kind: ErrorKind, message: string, tokenMissing = false, code: string | null = null) {
    super(message)
    this.name = "ApiError"
    this.status = status
    this.kind = kind
    this.tokenMissing = tokenMissing
    this.code = code
  }
}

export type TransportKind = "tauri" | "browser"
/** Decided once at load. */
export const TRANSPORT: TransportKind = isTauri() ? "tauri" : "browser"

interface ConsoleAuth {
  base: string
  token: string
}

let authPromise: Promise<ConsoleAuth> | null = null

function tauriAuth(): Promise<ConsoleAuth> {
  if (!authPromise) {
    authPromise = tauriInvoke<ConsoleAuth>("console_auth").catch((e: unknown) => {
      authPromise = null
      throw new ApiError(401, "unauthorized", `Could not read the console token: ${String(e)}`, true)
    })
  }
  return authPromise
}

function kindFor(status: number): ErrorKind {
  if (status === 401 || status === 403) return "unauthorized"
  if (status === 404) return "not_found"
  if (status === 423) return "locked"
  if (status >= 400 && status < 500) return "bad_request"
  return "server"
}

function errorMessage(data: unknown): string | null {
  return data && typeof data === "object" && "error" in data ? String((data as { error: unknown }).error) : null
}

function errorCode(data: unknown): string | null {
  const code = data && typeof data === "object" && "code" in data ? (data as { code: unknown }).code : null
  return typeof code === "string" ? code : null
}

async function httpRequest<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  let url = path
  const headers: Record<string, string> = { Accept: "application/json" }
  if (body !== undefined) headers["Content-Type"] = "application/json"

  if (TRANSPORT === "tauri") {
    const auth = await tauriAuth()
    url = auth.base.replace(/\/$/, "") + path
    headers.Authorization = `Bearer ${auth.token}`
  }

  let res: Response
  try {
    res = await fetch(url, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    })
  } catch {
    // memoryd restarts rewrite the token; drop the cached copy so the next call re-reads it.
    authPromise = null
    const where = TRANSPORT === "tauri" ? ` at ${url.slice(0, url.length - path.length)}` : ""
    throw new ApiError(0, "unreachable", `memoryd is not reachable${where}`)
  }

  if (res.status === 401 && TRANSPORT === "tauri" && !retried) {
    authPromise = null
    return httpRequest<T>(method, path, body, true)
  }

  const text = await res.text()
  let data: unknown = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = null
    }
  }

  if (!res.ok) {
    const proxyUnreachable = res.headers.get("x-memorylayer-unreachable") === "1"
    // Vite's own proxy fallback answers 502/504 text/plain when the target refuses the connection.
    if (proxyUnreachable || ((res.status === 502 || res.status === 504) && data === null)) {
      throw new ApiError(res.status, "unreachable", errorMessage(data) ?? "memoryd is not reachable")
    }
    throw new ApiError(
      res.status,
      kindFor(res.status),
      errorMessage(data) ?? `HTTP ${res.status}`,
      res.headers.get("x-memorylayer-token") === "missing",
      errorCode(data),
    )
  }
  return data as T
}

export function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  return httpRequest<T>(method, path, body)
}

/**
 * A GET whose body is not JSON (a frame's pixels), with the same auth as `request`. The caller reads the Response,
 * including its error body. Never cached by the browser (`no-store`), and cancellable.
 */
export async function requestRaw(path: string, signal?: AbortSignal, retried = false): Promise<Response> {
  let url = path
  const headers: Record<string, string> = {}
  if (TRANSPORT === "tauri") {
    const auth = await tauriAuth()
    url = auth.base.replace(/\/$/, "") + path
    headers.Authorization = `Bearer ${auth.token}`
  }
  let res: Response
  try {
    res = await fetch(url, { headers, cache: "no-store", credentials: "omit", signal })
  } catch (e) {
    if (signal?.aborted) throw e
    authPromise = null
    throw new ApiError(0, "unreachable", "memoryd is not reachable")
  }
  if (res.status === 401 && TRANSPORT === "tauri" && !retried) {
    authPromise = null
    return requestRaw(path, signal, true)
  }
  return res
}

/**
 * Opens memoryd's event stream (GET /v1/events, server-sent events) and resolves with the open response, whose body the
 * caller reads (lib/live.ts). A fetch rather than EventSource: EventSource cannot send headers, and the console token
 * never goes in a URL. So the stream carries the same bearer header as every other call (added here under Tauri, by the
 * dev proxy in the browser), and the caller's own `Last-Event-ID` when it reconnects. Fails with an ApiError like `request`.
 */
export async function openEventStream(lastEventId: string | null, signal: AbortSignal, retried = false): Promise<Response> {
  const path = "/v1/events"
  let url = path
  const headers: Record<string, string> = { Accept: "text/event-stream" }
  if (lastEventId) headers["Last-Event-ID"] = lastEventId
  if (TRANSPORT === "tauri") {
    const auth = await tauriAuth()
    url = auth.base.replace(/\/$/, "") + path
    headers.Authorization = `Bearer ${auth.token}`
  }
  let res: Response
  try {
    res = await fetch(url, { headers, cache: "no-store", signal })
  } catch (e) {
    if (signal.aborted) throw e
    authPromise = null
    throw new ApiError(0, "unreachable", "memoryd is not reachable")
  }
  if (res.status === 401 && TRANSPORT === "tauri" && !retried) {
    authPromise = null // memoryd restarted and wrote a new token
    void res.body?.cancel()
    return openEventStream(lastEventId, signal, true)
  }
  if (res.ok && res.body) return res
  const text = await res.text().catch(() => "")
  let data: unknown = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = null
  }
  if (res.headers.get("x-memorylayer-unreachable") === "1" || ((res.status === 502 || res.status === 504) && data === null)) {
    throw new ApiError(res.status, "unreachable", "memoryd is not reachable")
  }
  throw new ApiError(res.status, kindFor(res.status), errorMessage(data) ?? `HTTP ${res.status}`)
}

/** A query string from memoryd's own parameter names; empty values are left out. */
export function qs(params: Record<string, string | number | null | undefined>): string {
  const sp = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null || v === "") continue
    sp.set(k, String(v))
  }
  const s = sp.toString()
  return s ? `?${s}` : ""
}

export const enc = encodeURIComponent

/** Any thrown value as an ApiError, so views handle one error type. */
export function toApiError(e: unknown): ApiError {
  if (e instanceof ApiError) return e
  return new ApiError(0, "server", e instanceof Error ? e.message : String(e))
}
