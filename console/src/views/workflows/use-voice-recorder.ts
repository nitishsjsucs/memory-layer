// The browser's own recorder for voice answers. The microphone is asked for only when `start` is called, and released
// (every track stopped) the moment recording stops, is cancelled, fails, or the component goes away, so nothing is
// recorded before the owner presses the button or after they stop. The recording exists only as a Blob in memory.
import { useCallback, useEffect, useRef, useState } from "react"

export type RecorderPhase = "idle" | "starting" | "recording"
export type RecorderProblem = "denied" | "absent" | "busy" | "unsupported" | "ended" | "failed"

/** Formats MediaRecorder may produce that memoryd (and the capture service's ffmpeg) accept, best first. */
const TYPES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/mp4", "audio/webm", "audio/ogg"]
const BITS_PER_SECOND = 64_000 // speech; two minutes is about 1 MB

interface Session {
  stream: MediaStream
  recorder: MediaRecorder
  keep: boolean
  hitLimit: boolean
  timer: number
  audio?: AudioContext
}

function pickType(): string | undefined {
  if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") return undefined
  return TYPES.find((t) => MediaRecorder.isTypeSupported(t))
}

function problemOf(e: unknown): RecorderProblem {
  const name = e instanceof DOMException || e instanceof Error ? e.name : ""
  if (name === "NotAllowedError" || name === "SecurityError") return "denied"
  if (name === "NotFoundError" || name === "OverconstrainedError") return "absent"
  if (name === "NotReadableError" || name === "AbortError") return "busy"
  return "failed"
}

function release(s: Session): void {
  window.clearInterval(s.timer)
  for (const t of s.stream.getTracks()) {
    t.onended = null
    t.stop()
  }
  if (s.audio) void s.audio.close().catch(() => {})
}

/**
 * Records up to `maxSeconds`. `onRecorded(blob, hitLimit)` is called once per recording the owner stopped (or that
 * reached the limit); a cancelled or failed recording is dropped.
 */
export function useVoiceRecorder(maxSeconds: number, onRecorded: (blob: Blob, hitLimit: boolean) => void) {
  const [phase, setPhase] = useState<RecorderPhase>("idle")
  const [remaining, setRemaining] = useState(maxSeconds)
  const [level, setLevel] = useState(0)
  const [problem, setProblem] = useState<RecorderProblem | null>(null)
  const session = useRef<Session | null>(null)
  const starting = useRef(0) // bumped by cancel, so a microphone granted after Cancel is released at once
  const mounted = useRef(true)
  const deliver = useRef(onRecorded)
  deliver.current = onRecorded

  const finish = useCallback((keep: boolean, hitLimit = false) => {
    const s = session.current
    if (!s) return
    session.current = null
    s.keep = keep
    s.hitLimit = hitLimit
    if (s.recorder.state !== "inactive") s.recorder.stop() // its onstop releases the microphone and delivers (or drops)
    else release(s)
    if (mounted.current) {
      setPhase("idle")
      setLevel(0)
    }
  }, [])

  const start = useCallback(async () => {
    if (session.current || phase === "starting") return
    setProblem(null)
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      setProblem("unsupported")
      return
    }
    const attempt = ++starting.current
    setPhase("starting")
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true }, video: false })
    } catch (e) {
      if (mounted.current && attempt === starting.current) {
        setPhase("idle")
        setProblem(problemOf(e))
      }
      return
    }
    if (!mounted.current || attempt !== starting.current) {
      for (const t of stream.getTracks()) t.stop() // cancelled while the browser was asking
      return
    }
    let recorder: MediaRecorder
    try {
      const mimeType = pickType()
      recorder = new MediaRecorder(stream, { ...(mimeType ? { mimeType } : {}), audioBitsPerSecond: BITS_PER_SECOND })
    } catch {
      for (const t of stream.getTracks()) t.stop()
      setPhase("idle")
      setProblem("unsupported")
      return
    }
    const chunks: Blob[] = []
    const s: Session = { stream, recorder, keep: false, hitLimit: false, timer: 0 }
    recorder.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data)
    }
    recorder.onstop = () => {
      release(s)
      const blob = new Blob(chunks, { type: recorder.mimeType || chunks[0]?.type || "audio/webm" })
      chunks.length = 0
      if (s.keep && mounted.current) deliver.current(blob, s.hitLimit)
    }
    recorder.onerror = () => {
      if (session.current === s) {
        finish(false)
        setProblem("failed")
      }
    }
    for (const t of stream.getAudioTracks()) {
      t.onended = () => {
        if (session.current === s) {
          finish(false)
          if (mounted.current) setProblem("ended")
        }
      }
    }
    let analyser: AnalyserNode | null = null
    let samples: Uint8Array<ArrayBuffer> | null = null
    try {
      const audio = new AudioContext()
      s.audio = audio
      analyser = audio.createAnalyser()
      analyser.fftSize = 512
      audio.createMediaStreamSource(stream).connect(analyser)
      samples = new Uint8Array(analyser.fftSize)
      void audio.resume().catch(() => {})
    } catch {
      analyser = null // no meter; the recording itself still works and the Recording label still shows
    }
    const startedAt = Date.now()
    recorder.start()
    session.current = s
    setRemaining(maxSeconds)
    setLevel(0)
    setPhase("recording")
    s.timer = window.setInterval(() => {
      if (session.current !== s) return
      const left = Math.max(0, maxSeconds - Math.floor((Date.now() - startedAt) / 1000))
      setRemaining(left)
      if (analyser && samples) {
        analyser.getByteTimeDomainData(samples)
        let sum = 0
        for (const v of samples) sum += ((v - 128) / 128) ** 2
        setLevel(Math.min(1, Math.sqrt(sum / samples.length) * 4))
      }
      if (left <= 0) finish(true, true)
    }, 100)
  }, [finish, maxSeconds, phase])

  const stop = useCallback(() => finish(true), [finish])
  const cancel = useCallback(() => {
    starting.current++
    if (phase === "starting") setPhase("idle")
    finish(false)
  }, [finish, phase])

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      starting.current++
      const s = session.current
      if (s) {
        session.current = null
        s.keep = false
        if (s.recorder.state !== "inactive") s.recorder.stop()
        release(s)
      }
    }
  }, [])

  return { phase, remaining, level, problem, clearProblem: () => setProblem(null), start, stop, cancel }
}
