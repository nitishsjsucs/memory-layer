// Voice answers (docs/control-api.md, "Voice answers"): the owner answers a workflow's open questions by speaking.
//
// The recording goes to memoryd as the request body of POST /v1/voice/transcribe, through an XMLHttpRequest rather than
// `request` (transport.ts): it is audio, not JSON, and only XHR reports when the upload has finished, which is when the
// console can say "transcribing" instead of "uploading". Everything else is JSON through `request`.

import type { Sample } from "./demo"
import { isTauri, tauriInvoke } from "../tauri"
import { enc, qs, request, TRANSPORT } from "./transport"

export interface VoiceEngine {
  name: string | null
  /** true: runs on this Mac; false: a cloud service (memoryd refuses to send it a recording); null: memoryd cannot tell. */
  local: boolean | null
  off?: boolean
  why?: string
  host?: string
}

export interface VoiceStatus {
  available: boolean
  /** The sandbox's sample capture service: every recording comes back as the same invented transcript. */
  sample: boolean
  engine: VoiceEngine
  /** Where the recording goes, in memoryd's words; shown before the first recording. */
  notice: string
  problem: string | null
  code: string | null
  model: string
  limits: { seconds: number; bytes: number; transcript_chars: number }
}

export interface VoiceAnswer {
  question: string
  answer: string
  /** The words in the transcript the answer rests on (memoryd checked they are there). */
  quote: string
}

export interface VoiceFill {
  answers: VoiceAnswer[]
  /** How many answers the model proposed; `dropped` says why memoryd kept fewer. */
  offered: number
  dropped: { total: number; reasons: Record<string, number> }
  questions: string[]
  masked: Record<string, number>
  /** The sandbox's prepared fill stood in for the model (nothing was sent to one); `sample` says how it was made. */
  recorded: boolean
  sample?: Sample | null
  model: string | null
  receipt_id: number | null
}

export interface VoiceTranscript {
  transcript: string
  chars: number
  sample: boolean
  engine: VoiceEngine
  fill?: VoiceFill
}

/** A voice step that did not happen, with memoryd's `code` (too_large, no_transcription, cloud_engine, …) and words. */
export class VoiceError extends Error {
  code: string
  status: number

  constructor(code: string, status: number, message: string) {
    super(message)
    this.name = "VoiceError"
    this.code = code
    this.status = status
  }
}

interface ConsoleAuth {
  base: string
  token: string
}

export const voiceApi = {
  voiceStatus: () => request<VoiceStatus>("GET", "/v1/voice"),
  /** Map a transcript onto the workflow's open questions (only `questions`, when given). Saves nothing. */
  fillFromVoice: (id: string, transcript: string, questions?: string[]) =>
    request<VoiceFill>("POST", `/v1/workflows/${enc(id)}/voice/fill`, { transcript, questions }),
  /** Sandbox only: a stand-in recording, transcribed by the sample capture service (and filled, with `workflow_id`). */
  demoVoiceTranscribe: (workflowId?: string) =>
    request<VoiceTranscript>("POST", "/v1/demo/voice/transcribe", workflowId ? { workflow_id: workflowId } : {}),
}

/**
 * Sends one recording to memoryd and resolves with its transcript. `onSent` fires when the last byte has left the
 * console (memoryd is then transcribing). Aborting `signal` cancels the request. Fails with a VoiceError.
 */
export async function uploadRecording(
  blob: Blob,
  workflowId: string,
  opts: { onSent?: () => void; signal?: AbortSignal } = {},
): Promise<VoiceTranscript> {
  const path = `/v1/voice/transcribe${qs({ workflow: workflowId })}`
  let url = path
  let token: string | null = null
  if (TRANSPORT === "tauri" && isTauri()) {
    // The same console_auth command transport.ts uses; read fresh, since memoryd rewrites the token on every start.
    let auth: ConsoleAuth
    try {
      auth = await tauriInvoke<ConsoleAuth>("console_auth")
    } catch (e) {
      throw new VoiceError("unauthorized", 401, `Could not read the console token: ${String(e)}`)
    }
    url = auth.base.replace(/\/$/, "") + path
    token = auth.token
  }
  return new Promise<VoiceTranscript>((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open("POST", url)
    xhr.setRequestHeader("Accept", "application/json")
    xhr.setRequestHeader("Content-Type", blob.type || "audio/webm")
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`)
    xhr.upload.onload = () => opts.onSent?.()
    xhr.onload = () => {
      let data: unknown = null
      try {
        data = xhr.responseText ? JSON.parse(xhr.responseText) : null
      } catch {
        data = null
      }
      if (xhr.status >= 200 && xhr.status < 300 && data && typeof data === "object") {
        resolve(data as VoiceTranscript)
        return
      }
      const body = (data && typeof data === "object" ? data : {}) as { error?: unknown; code?: unknown }
      if (xhr.getResponseHeader("x-memorylayer-unreachable") === "1" || ((xhr.status === 502 || xhr.status === 504) && !data)) {
        reject(new VoiceError("unreachable", xhr.status, "memoryd is not reachable, so the recording was not sent."))
        return
      }
      reject(
        new VoiceError(
          typeof body.code === "string" ? body.code : xhr.status === 401 ? "unauthorized" : "failed",
          xhr.status,
          typeof body.error === "string" ? body.error : `memoryd answered ${xhr.status}.`,
        ),
      )
    }
    xhr.onerror = () => reject(new VoiceError("unreachable", 0, "memoryd is not reachable, so the recording was not sent."))
    xhr.onabort = () => reject(new DOMException("The recording was cancelled.", "AbortError"))
    if (opts.signal?.aborted) {
      reject(new DOMException("The recording was cancelled.", "AbortError"))
      return
    }
    opts.signal?.addEventListener("abort", () => xhr.abort(), { once: true })
    xhr.send(blob)
  })
}
