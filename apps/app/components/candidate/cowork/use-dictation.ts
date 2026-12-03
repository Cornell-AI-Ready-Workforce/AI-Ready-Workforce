"use client"

import { useRef, useState } from "react"

import { useMountEffect } from "@/hooks/use-mount-effect"
import type { CandidateWorkspaceDictationTranscription } from "@/lib/aiw/types"

const MAX_RECORDING_MS = 120_000
// A getUserMedia call that never resolves or rejects (an OS/browser permission
// prompt the candidate ignores) must not strand the composer in
// "Starting microphone…"; after this it is treated as a retryable transient
// failure, not the blocked state.
const START_TIMEOUT_MS = 20_000
const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"] as const

export type DictationState =
  | "idle"
  | "requesting"
  | "recording"
  | "transcribing"
  | "ready"
  | "blocked"
  | "error"

function isBusy(state: DictationState): boolean {
  return state === "requesting" || state === "recording" || state === "transcribing"
}

function recordingMimeType(): string | undefined {
  if (typeof MediaRecorder === "undefined") return undefined
  if (typeof MediaRecorder.isTypeSupported !== "function") return undefined
  return MIME_CANDIDATES.find((candidate) => MediaRecorder.isTypeSupported(candidate))
}

// Outside the hook because React Compiler cannot lower the options conditional
// inside the setup try. A throw still reaches that try's catch.
function createRecorder(stream: MediaStream): MediaRecorder {
  const mimeType = recordingMimeType()
  return new MediaRecorder(stream, mimeType ? { mimeType } : undefined)
}

// Infallible: neither enumerating the tracks nor stopping one may throw out of
// here, or it would skip the ref cleanup and error transition that follow it in
// the setup catch. (Spec-wise MediaStreamTrack.stop() does not throw; this is
// defensive guarding.)
function stopStream(stream: MediaStream | null): void {
  if (!stream) return
  let tracks: MediaStreamTrack[]
  try {
    tracks = stream.getTracks()
  } catch {
    return
  }
  for (const track of tracks) {
    try {
      track.stop()
    } catch {
      // best-effort
    }
  }
}

function microphoneUnavailable(error: unknown): boolean {
  return error instanceof DOMException && (
    error.name === "NotAllowedError" || error.name === "NotFoundError"
  )
}

function microphoneError(): string {
  return "Couldn’t start the microphone. Try again or keep typing."
}

// Detach the recorder handlers best-effort: the setters can themselves throw, and
// a throw here (especially from the setup catch) must never escape and skip the
// stream cleanup or the error transition that follow it.
function detachRecorder(recorder: MediaRecorder | null): void {
  if (!recorder) return
  try {
    recorder.ondataavailable = null
  } catch {
    // best-effort
  }
  try {
    recorder.onstop = null
  } catch {
    // best-effort
  }
}

// The trimmed transcript, or "" when the request fails or returns no speech:
// both end in the same retryable error. A failure is returned, not thrown,
// because React Compiler cannot lower a throw inside try/catch.
async function transcribedText(
  onTranscribe: (audio: Blob, durationMs: number) => Promise<CandidateWorkspaceDictationTranscription>,
  audio: Blob,
  durationMs: number,
): Promise<string> {
  try {
    const result = await onTranscribe(audio, durationMs)
    return result.transcript.trim()
  } catch {
    return ""
  }
}

// False when the editing callback throws. That throw ends in the same retryable
// transcription error, as it did when the callback ran inside the try; it is
// caught here because React Compiler cannot lower that try.
function appliedDraft(onValueChange: (value: string) => void, draft: string): boolean {
  try {
    onValueChange(draft)
    return true
  } catch {
    return false
  }
}

export type DictationController = {
  state: DictationState
  error: string | null
  /** Browser has denied the mic (proactively or on a failed click): show the
   *  quiet-blocked control (disabled + tooltip), no banner. */
  blocked: boolean
  start: () => void
  stop: () => void
  cancel: () => void
}

export function useDictation({
  value,
  disabled,
  onValueChange,
  onBusyChange,
  onTranscribe,
}: {
  value: string
  disabled: boolean
  onValueChange: (value: string) => void
  onBusyChange: (busy: boolean) => void
  onTranscribe: (
    audio: Blob,
    durationMs: number,
  ) => Promise<CandidateWorkspaceDictationTranscription>
}): DictationController {
  const [state, setState] = useState<DictationState>("idle")
  const [error, setError] = useState<string | null>(null)
  // Proactively-read browser microphone permission (null until the Permissions
  // API answers, or when it is unsupported/throws — behavior is then exactly
  // today's click-driven detection).
  const [micPermission, setMicPermission] = useState<PermissionState | null>(null)
  const recorderRef = useRef<MediaRecorder | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const chunksRef = useRef<Blob[]>([])
  const originalDraftRef = useRef("")
  const startedAtRef = useRef(0)
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const startTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  // Each acquisition, recorder callback, and transcription belongs to one
  // attempt. Cancellation and effect cleanup invalidate it before teardown.
  const attemptRef = useRef(0)
  const mountedRef = useRef(true)
  // Set synchronously the instant a stop() (manual or the max-duration auto-stop)
  // is invoked. recorder.stop() flips the recorder inactive but dispatches onstop
  // asynchronously, so `state` stays "recording" in the gap; a denied permission
  // event landing there must NOT tear the capture down — the audio is taken and
  // the transcription is about to run.
  const finalizingRef = useRef(false)
  // Mirror of `state` for the permission-change handler, which runs outside
  // render and must read the CURRENT state, not a mount-captured stale one.
  const stateRef = useRef<DictationState>("idle")
  // Why the control is blocked, so a later grant re-opens ONLY a permission
  // block — never a device block (no MediaRecorder / NotFoundError) that a grant
  // still can't fix.
  const blockedCauseRef = useRef<"permission" | "device" | null>(null)

  const transition = (next: DictationState) => {
    stateRef.current = next
    setState(next)
    onBusyChange(isBusy(next))
  }

  const clearRecording = () => {
    finalizingRef.current = false
    if (timeoutRef.current) clearTimeout(timeoutRef.current)
    timeoutRef.current = null
    if (startTimeoutRef.current) clearTimeout(startTimeoutRef.current)
    startTimeoutRef.current = null
    const recorder = recorderRef.current
    detachRecorder(recorder)
    if (recorder?.state === "recording") {
      try {
        recorder.stop()
      } catch {
        // Release the tracks even if the recorder cannot stop cleanly.
      }
    }
    stopStream(streamRef.current)
    streamRef.current = null
    recorderRef.current = null
    chunksRef.current = []
  }

  const finishRecording = async (recorder: MediaRecorder, isStale: () => boolean) => {
    if (isStale()) return
    const durationMs = Math.max(1, Date.now() - startedAtRef.current)
    const audio = new Blob(chunksRef.current, { type: recorder.mimeType || "audio/webm" })
    clearRecording()
    if (audio.size === 0) {
      setError("No speech was captured. Try again or keep typing.")
      transition("error")
      return
    }
    transition("transcribing")
    const transcript = await transcribedText(onTranscribe, audio, durationMs)
    if (isStale()) return
    const original = originalDraftRef.current.trimEnd()
    if (!transcript || !appliedDraft(onValueChange, original ? `${original}\n${transcript}` : transcript)) {
      setError("Couldn’t transcribe that recording. Try again or keep typing.")
      transition("error")
      return
    }
    setError(null)
    transition("ready")
  }

  const start = async () => {
    if (disabled || isBusy(state)) return
    if (typeof MediaRecorder === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      blockedCauseRef.current = "device"
      setError(null)
      transition("blocked")
      return
    }
    // Claim this attempt; a stale token means a cancel/new-start/denied/timeout
    // has superseded us, so drop our work and release any stream we acquired.
    const attempt = (attemptRef.current += 1)
    const isStale = () => attemptRef.current !== attempt || !mountedRef.current
    originalDraftRef.current = value
    setError(null)
    transition("requesting")
    // Bumping the token abandons a still-pending acquisition so a late resolve
    // releases its stream instead of building a recorder.
    startTimeoutRef.current = setTimeout(() => {
      if (isStale()) return
      attemptRef.current += 1
      clearRecording()
      setError(microphoneError())
      transition("error")
    }, START_TIMEOUT_MS)

    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch (caught) {
      if (isStale()) return
      attemptRef.current += 1
      clearRecording()
      if (microphoneUnavailable(caught)) {
        blockedCauseRef.current =
          caught instanceof DOMException && caught.name === "NotAllowedError"
            ? "permission"
            : "device"
        setError(null)
        transition("blocked")
      } else {
        setError(microphoneError())
        transition("error")
      }
      return
    }

    // Acquisition settled first for this attempt; a late-arriving stream after a
    // cancel/denial is dropped here.
    if (isStale()) {
      stopStream(stream)
      return
    }
    if (startTimeoutRef.current) clearTimeout(startTimeoutRef.current)
    startTimeoutRef.current = null

    // Recorder setup is arbitrated separately from acquisition: a throw from the
    // constructor or start() must stop the just-acquired stream and surface the
    // retryable error, never silently strand the "requesting" state.
    let recorder: MediaRecorder | null = null
    try {
      recorder = createRecorder(stream)
      recorder.ondataavailable = (event) => {
        if (!isStale() && event.data.size > 0) chunksRef.current.push(event.data)
      }
      recorder.onstop = () => {
        void finishRecording(recorder as MediaRecorder, isStale)
      }
      startedAtRef.current = Date.now()
      recorder.start()
      streamRef.current = stream
      recorderRef.current = recorder
      transition("recording")
      timeoutRef.current = setTimeout(() => {
        if (recorder && recorder.state === "recording") {
          finalizingRef.current = true
          recorder.stop()
        }
      }, MAX_RECORDING_MS)
    } catch {
      // Best-effort detach (guarded), then guaranteed stream cleanup + error
      // transition — no re-throwing setter can skip them.
      attemptRef.current += 1
      detachRecorder(recorder)
      stopStream(stream)
      streamRef.current = null
      recorderRef.current = null
      setError(microphoneError())
      transition("error")
    }
  }

  const stop = () => {
    const recorder = recorderRef.current
    if (recorder?.state === "recording") {
      finalizingRef.current = true
      recorder.stop()
    }
  }

  const cancel = () => {
    attemptRef.current += 1
    if (state === "ready") onValueChange(originalDraftRef.current)
    clearRecording()
    setError(null)
    transition("idle")
  }

  useMountEffect(() => {
    mountedRef.current = true
    // Activity keeps React state while disconnecting effects. The capture was
    // released, so a restored composer must allow typing and recording again.
    if (isBusy(stateRef.current)) transition("idle")
    return () => {
      mountedRef.current = false
      attemptRef.current += 1
      clearRecording()
    }
  })

  // Live browser microphone permission, driving the state machine directly. On
  // "denied": invalidate any in-flight attempt, stop live capture (draft
  // preserved), and fall to the derived quiet-blocked state. On
  // "granted"/"prompt": un-latch a click-driven block so the control re-enables
  // without a reload. Unsupported/throwing browsers keep click-driven detection.
  useMountEffect(() => {
    let status: PermissionStatus | null = null
    let active = true
    const apply = (next: PermissionState) => {
      if (!active) return
      setMicPermission(next)
      if (next === "denied") {
        if (finalizingRef.current) {
          // A stop() is finalizing: the audio is captured and onstop is still
          // pending. Preserve the handler and chunks so the transcription lands;
          // just release the mic tracks best-effort.
          stopStream(streamRef.current)
        } else if (stateRef.current === "requesting" || stateRef.current === "recording") {
          // Tear down only an in-progress acquisition/live recording. A captured
          // recording that is transcribing, or a ready transcript awaiting
          // accept/cancel, must complete untouched — the derived quiet-blocked
          // state still prevents a NEW start.
          attemptRef.current += 1
          clearRecording()
          setError(null)
          transition("idle")
        }
      } else if (stateRef.current === "blocked" && blockedCauseRef.current === "permission") {
        // A re-grant/re-prompt un-latches ONLY a permission-caused block; a
        // device block (no MediaRecorder / NotFoundError) still can't work.
        blockedCauseRef.current = null
        transition("idle")
      }
    }
    const syncPermission = () => {
      if (status) apply(status.state)
    }
    try {
      // Separate guards: React Compiler cannot lower optional chaining inside
      // try/catch, and the navigator.permissions getter must stay inside the try.
      const permissions = navigator.permissions
      if (!permissions) return
      if (!permissions.query) return
      void permissions
        .query({ name: "microphone" })
        .then((result) => {
          if (!active) return
          status = result
          apply(result.state)
          result.addEventListener("change", syncPermission)
        })
        .catch(() => {
          // The "microphone" permission name is unsupported here — keep today's behavior.
        })
    } catch {
      // navigator.permissions.query threw synchronously — keep today's behavior.
    }
    return () => {
      active = false
      status?.removeEventListener("change", syncPermission)
    }
  })

  const blocked = state === "blocked" || micPermission === "denied"
  return { state, error, blocked, start, stop, cancel }
}
