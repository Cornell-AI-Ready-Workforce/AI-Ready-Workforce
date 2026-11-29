/**
 * Quiet-blocked microphone contract for the composer dictation control:
 * proactive Permissions-API detection of a browser-denied mic (disabled +
 * tooltip, no click, live both-directions flips, including mid-request and
 * mid-recording revocation and un-latching a click-blocked control), race-safe
 * start arbitration across cancel/retry and recorder-setup failures, and a 20s
 * pending-start timeout that turns a getUserMedia that never settles into a
 * retryable transient failure rather than a dead-end "Starting microphone…".
 */

import { act, fireEvent, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import {
  deferred, FakeRecorder, installMedia, installPermissions, makeStream, mic, mockPermissionStatus,
  recorders, renderDictation, setupDictationFixtures, TRANSCRIPT,
} from "./inline-dictation-fixtures"

setupDictationFixtures()

describe("InlineDictation proactive permission detection", () => {
  it("disables the mic with the tooltip when the browser already denied it, without a click", async () => {
    const getUserMedia = vi.fn()
    installMedia(getUserMedia as unknown as () => Promise<MediaStream>)
    installPermissions(vi.fn(async () => mockPermissionStatus("denied")))

    renderDictation()

    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
    expect(screen.queryByRole("alert")).toBeNull()
    expect(getUserMedia).not.toHaveBeenCalled()

    const user = userEvent.setup()
    await user.tab()
    expect(mic()).toHaveFocus()
    expect(mic()).toHaveAccessibleDescription("Microphone blocked in browser settings")
    expect(await screen.findByText("Microphone blocked in browser settings", { selector: '[data-slot="tooltip-content"]' })).toBeVisible()
    await user.keyboard("{Enter} ")
    expect(getUserMedia).not.toHaveBeenCalled()
  })

  it("re-enables the control when the permission flips granted, and disables it again when it flips back", async () => {
    installMedia(vi.fn() as unknown as () => Promise<MediaStream>)
    const status = mockPermissionStatus("denied")
    installPermissions(vi.fn(async () => status))

    renderDictation()
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))

    act(() => status.flip("granted"))
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))

    act(() => status.flip("denied"))
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
  })

  it("keeps the mic enabled at an undecided (prompt) permission and starts on click", async () => {
    const getUserMedia = vi.fn().mockReturnValue(new Promise<MediaStream>(() => {}))
    installMedia(getUserMedia)
    installPermissions(vi.fn(async () => mockPermissionStatus("prompt")))

    renderDictation()
    // Flush the async permission query: a "prompt" answer must NOT disable the
    // control (guards against an over-eager "disable everything non-granted").
    await act(async () => {})
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")

    fireEvent.click(mic())
    await waitFor(() => expect(getUserMedia).toHaveBeenCalledTimes(1))
  })

  it("keeps today's click-driven behavior when the Permissions API is unsupported", async () => {
    installMedia(vi.fn().mockRejectedValue(new DOMException("blocked", "NotAllowedError")))
    installPermissions(() => {
      throw new Error("permissions unsupported")
    })

    renderDictation()
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")

    fireEvent.click(mic())
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
    expect(screen.queryByRole("alert")).toBeNull()
  })

  it("blocks and releases the late stream when permission is denied mid-request", async () => {
    const status = mockPermissionStatus("prompt")
    installPermissions(vi.fn(async () => status))
    const pending = deferred<MediaStream>()
    const stream = makeStream()
    installMedia(() => pending.promise)

    renderDictation()
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await screen.findByText("Starting microphone…")

    act(() => status.flip("denied"))
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
    expect(screen.queryByText("Starting microphone…")).toBeNull()

    await act(async () => {
      pending.resolve(stream)
    })
    expect(recorders).toHaveLength(0)
    expect(stream.tracks[0].stop).toHaveBeenCalled()
  })

  it("stops recording and blocks, preserving the draft, when permission is denied mid-recording", async () => {
    const status = mockPermissionStatus("granted")
    installPermissions(vi.fn(async () => status))
    const stream = makeStream()
    installMedia(vi.fn().mockResolvedValue(stream))

    const { onValueChange } = renderDictation({ value: "My typed draft" })
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await screen.findByText("Recording…")

    act(() => status.flip("denied"))
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
    expect(screen.queryByText("Recording…")).toBeNull()
    expect(stream.tracks[0].stop).toHaveBeenCalled()
    expect(onValueChange).not.toHaveBeenCalled()
  })

  it("re-enables a click-blocked control when the browser permission flips to granted", async () => {
    const status = mockPermissionStatus("prompt")
    installPermissions(vi.fn(async () => status))
    installMedia(vi.fn().mockRejectedValue(new DOMException("blocked", "NotAllowedError")))

    renderDictation()
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    // Click-driven blocked: state === "blocked".
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))

    act(() => status.flip("granted"))
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
  })

  it("lets an in-flight transcription finish when permission is denied mid-transcribing", async () => {
    const status = mockPermissionStatus("granted")
    installPermissions(vi.fn(async () => status))
    installMedia(vi.fn().mockResolvedValue(makeStream()))
    const transcription = deferred<typeof TRANSCRIPT>()
    const onTranscribe = vi.fn().mockReturnValue(transcription.promise)
    const onValueChange = vi.fn()

    renderDictation({ value: "Draft", onTranscribe, onValueChange })
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    await screen.findByText("Transcribing…")

    // Denial while the transcription promise is in flight must NOT kill it.
    act(() => status.flip("denied"))
    expect(screen.getByText("Transcribing…")).toBeInTheDocument()

    await act(async () => {
      transcription.resolve(TRANSCRIPT)
    })
    await screen.findByText("Transcript ready")
    expect(onValueChange).toHaveBeenCalledWith("Draft\nDictated line")
  })

  it("lands the captured transcript when permission is denied in the async gap after stop() is clicked", async () => {
    // stop() flips the recorder inactive but onstop dispatches asynchronously, so
    // `state` is still "recording" in the gap. A denial there must release the mic
    // yet preserve the captured audio + handler so the transcription still runs.
    FakeRecorder.manualDispatch = true
    const status = mockPermissionStatus("granted")
    installPermissions(vi.fn(async () => status))
    const stream = makeStream()
    installMedia(vi.fn().mockResolvedValue(stream))
    const onValueChange = vi.fn()

    renderDictation({
      value: "My draft",
      onTranscribe: vi.fn().mockResolvedValue(TRANSCRIPT),
      onValueChange,
    })
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await screen.findByText("Recording…")

    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    // Denied lands before the deferred onstop fires.
    act(() => status.flip("denied"))
    expect(stream.tracks[0].stop).toHaveBeenCalled()

    // The deferred dataavailable/onstop now dispatch; the transcription completes.
    await act(async () => {
      recorders[0].flush()
    })
    await screen.findByText("Transcript ready")
    expect(onValueChange).toHaveBeenCalledWith("My draft\nDictated line")
  })

  it("keeps a ready transcript and its cancel-restore path when permission is denied at ready", async () => {
    const status = mockPermissionStatus("granted")
    installPermissions(vi.fn(async () => status))
    installMedia(vi.fn().mockResolvedValue(makeStream()))
    const onValueChange = vi.fn()

    renderDictation({
      value: "Original draft",
      onTranscribe: vi.fn().mockResolvedValue(TRANSCRIPT),
      onValueChange,
    })
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await screen.findByText("Recording…")
    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    await screen.findByText("Transcript ready")
    expect(onValueChange).toHaveBeenLastCalledWith("Original draft\nDictated line")

    // Denial at ready must not destroy the accept/cancel state.
    act(() => status.flip("denied"))
    expect(screen.getByText("Transcript ready")).toBeInTheDocument()

    // Cancel still restores the original typed draft.
    fireEvent.click(screen.getByRole("button", { name: "Cancel dictation" }))
    expect(onValueChange).toHaveBeenLastCalledWith("Original draft")
  })

  it("keeps a device block (no MediaRecorder) blocked even after the permission is granted", async () => {
    const status = mockPermissionStatus("prompt")
    installPermissions(vi.fn(async () => status))
    // MediaRecorder + mediaDevices intentionally absent → a device block, not a
    // permission block, on click.
    renderDictation()
    await waitFor(() => expect(mic()).not.toHaveAttribute("aria-disabled", "true"))
    fireEvent.click(mic())
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))

    act(() => status.flip("granted"))
    // A grant cannot conjure a recorder, so the control stays blocked.
    await waitFor(() => expect(mic()).toHaveAttribute("aria-disabled", "true"))
    expect(mic()).toHaveAttribute("aria-disabled", "true")
  })
})

describe("InlineDictation start arbitration", () => {
  it("runs exactly one recorder and stops the abandoned stream when a cancelled request resolves late", async () => {
    const streamA = makeStream()
    const streamB = makeStream()
    const first = deferred<MediaStream>()
    const second = deferred<MediaStream>()
    installMedia(
      vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise),
    )

    renderDictation()
    fireEvent.click(mic()) // request A
    await screen.findByText("Starting microphone…")
    fireEvent.click(screen.getByRole("button", { name: "Cancel dictation" }))
    await screen.findByRole("button", { name: "Start dictation" })
    fireEvent.click(mic()) // request B
    await screen.findByText("Starting microphone…")

    // B wins the race and starts recording.
    await act(async () => {
      second.resolve(streamB)
    })
    await screen.findByText("Recording…")

    // A's cancelled acquisition resolves late — it must be discarded, not build a
    // second recorder, and its stream must be stopped.
    await act(async () => {
      first.resolve(streamA)
    })
    expect(recorders).toHaveLength(1)
    expect(recorders[0].stream).toBe(streamB)
    expect(streamA.tracks[0].stop).toHaveBeenCalled()
    expect(streamB.tracks[0].stop).not.toHaveBeenCalled()
  })

  it("surfaces a retryable error and stops the stream when the MediaRecorder constructor throws", async () => {
    FakeRecorder.ctorThrows = true
    const stream = makeStream()
    installMedia(vi.fn().mockResolvedValue(stream))

    const { onValueChange } = renderDictation({ value: "Draft kept" })
    fireEvent.click(mic())

    expect(
      await screen.findByText("Couldn’t start the microphone. Try again or keep typing."),
    ).toBeInTheDocument()
    expect(stream.tracks[0].stop).toHaveBeenCalled()
    expect(recorders).toHaveLength(0)
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")
    expect(onValueChange).not.toHaveBeenCalled()
  })

  it("surfaces a retryable error and stops the stream when recorder.start() throws", async () => {
    FakeRecorder.startThrows = true
    const stream = makeStream()
    installMedia(vi.fn().mockResolvedValue(stream))

    const { onValueChange } = renderDictation({ value: "Draft kept" })
    fireEvent.click(mic())

    expect(
      await screen.findByText("Couldn’t start the microphone. Try again or keep typing."),
    ).toBeInTheDocument()
    expect(stream.tracks[0].stop).toHaveBeenCalled()
    expect(recorders).toHaveLength(1)
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")
    expect(onValueChange).not.toHaveBeenCalled()
  })

  it("still stops the stream and shows the retryable error when the recorder handler setters and track.stop() throw", async () => {
    // The detachment setters can re-throw inside the catch, and stopStream must
    // stay infallible even if track.stop() throws; cleanup + the error
    // transition must still run.
    FakeRecorder.settersThrow = true
    const stream = makeStream({ stopThrows: true })
    installMedia(vi.fn().mockResolvedValue(stream))

    const { onValueChange } = renderDictation({ value: "Draft kept" })
    fireEvent.click(mic())

    expect(
      await screen.findByText("Couldn’t start the microphone. Try again or keep typing."),
    ).toBeInTheDocument()
    expect(stream.tracks[0].stop).toHaveBeenCalled()
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")
    expect(onValueChange).not.toHaveBeenCalled()
  })
})

describe("InlineDictation pending-start timeout", () => {
  it("surfaces a retryable transient failure when getUserMedia never settles within 20s, preserving the draft", async () => {
    vi.useFakeTimers()
    installMedia(() => new Promise<MediaStream>(() => {}))

    const { onValueChange } = renderDictation({ value: "Typed work stays" })

    fireEvent.click(mic())
    expect(screen.getByText("Starting microphone…")).toBeInTheDocument()

    act(() => vi.advanceTimersByTime(20_000))

    expect(
      screen.getByText("Couldn’t start the microphone. Try again or keep typing."),
    ).toBeInTheDocument()
    expect(mic()).not.toHaveAttribute("aria-disabled", "true")
    expect(screen.queryByText("Starting microphone…")).toBeNull()
    expect(onValueChange).not.toHaveBeenCalled()
  })
})
