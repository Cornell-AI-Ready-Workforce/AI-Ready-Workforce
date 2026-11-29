import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, beforeEach, vi } from "vitest"

import { InlineDictation } from "@/components/candidate/cowork/inline-dictation"

type FakeTrack = { stop: ReturnType<typeof vi.fn> }
type FakeStream = MediaStream & { readonly tracks: FakeTrack[] }

export function makeStream({ stopThrows = false }: { stopThrows?: boolean } = {}): FakeStream {
  const tracks: FakeTrack[] = [
    {
      stop: vi.fn(() => {
        if (stopThrows) throw new Error("track stop failed")
      }),
    },
  ]
  return { getTracks: () => tracks, tracks } as unknown as FakeStream
}

export const recorders: FakeRecorder[] = []

export class FakeRecorder {
  static isTypeSupported = vi.fn(() => true)
  static ctorThrows = false
  static startThrows = false
  static settersThrow = false
  // When set, stop() only flips inactive; the dataavailable/onstop dispatch is
  // deferred to an explicit flush() — models the real async onstop gap.
  static manualDispatch = false
  stream: MediaStream
  state: RecordingState = "inactive"
  mimeType = "audio/webm"
  private _ondata: ((event: BlobEvent) => void) | null = null
  private _onstop: (() => void) | null = null
  constructor(stream: MediaStream) {
    if (FakeRecorder.ctorThrows) throw new Error("recorder constructor failed")
    this.stream = stream
    recorders.push(this)
  }
  get ondataavailable() {
    return this._ondata
  }
  set ondataavailable(value: ((event: BlobEvent) => void) | null) {
    if (FakeRecorder.settersThrow) throw new Error("ondataavailable setter failed")
    this._ondata = value
  }
  get onstop() {
    return this._onstop
  }
  set onstop(value: (() => void) | null) {
    if (FakeRecorder.settersThrow) throw new Error("onstop setter failed")
    this._onstop = value
  }
  start() {
    if (FakeRecorder.startThrows) throw new Error("recorder start failed")
    this.state = "recording"
  }
  stop() {
    this.state = "inactive"
    if (FakeRecorder.manualDispatch) return
    this.flush()
  }
  flush() {
    this._ondata?.({ data: new Blob(["voice"]) } as BlobEvent)
    this._onstop?.()
  }
}

export const TRANSCRIPT = {
  transcript: "Dictated line",
  receipt_id: "receipt-1",
  provider: "openai",
  model: "test-transcriber",
  retention_state: "raw_audio_retained",
} as const

export function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason?: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

type MockPermissionStatus = {
  state: PermissionState
  addEventListener: (type: string, cb: () => void) => void
  removeEventListener: (type: string, cb: () => void) => void
  flip: (next: PermissionState) => void
}

export function mockPermissionStatus(initial: PermissionState): MockPermissionStatus {
  const listeners = new Set<() => void>()
  const status: MockPermissionStatus = {
    state: initial,
    addEventListener: (_type, cb) => {
      listeners.add(cb)
    },
    removeEventListener: (_type, cb) => {
      listeners.delete(cb)
    },
    flip: (next) => {
      status.state = next
      listeners.forEach((cb) => cb())
    },
  }
  return status
}

export function installPermissions(query: () => unknown) {
  Object.defineProperty(navigator, "permissions", { configurable: true, value: { query } })
}

export function installMedia(getUserMedia: () => Promise<MediaStream>) {
  vi.stubGlobal("MediaRecorder", FakeRecorder)
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  })
}

export function renderDictation(props: Partial<Parameters<typeof InlineDictation>[0]> = {}) {
  const onValueChange = props.onValueChange ?? vi.fn()
  render(
    <InlineDictation
      mode="internal_test"
      value=""
      disabled={false}
      onValueChange={onValueChange}
      onBusyChange={vi.fn()}
      onTranscribe={vi.fn()}
      {...props}
    />,
  )
  return { onValueChange }
}

export const mic = () => screen.getByRole("button", { name: "Start dictation" })

export function setupDictationFixtures() {
  let originalMediaDevices: PropertyDescriptor | undefined
  let originalPermissions: PropertyDescriptor | undefined
  beforeEach(() => {
    originalMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices")
    originalPermissions = Object.getOwnPropertyDescriptor(navigator, "permissions")
    recorders.length = 0
    FakeRecorder.ctorThrows = false
    FakeRecorder.startThrows = false
    FakeRecorder.settersThrow = false
    FakeRecorder.manualDispatch = false
  })

  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.unstubAllGlobals()
    if (originalMediaDevices) Object.defineProperty(navigator, "mediaDevices", originalMediaDevices)
    else Reflect.deleteProperty(navigator, "mediaDevices")
    if (originalPermissions) Object.defineProperty(navigator, "permissions", originalPermissions)
    else Reflect.deleteProperty(navigator, "permissions")
  })
}
