import { act, render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Activity } from "react"
import { describe, expect, it, vi } from "vitest"

import { InlineDictation } from "@/components/candidate/cowork/inline-dictation"

import {
  deferred, installMedia, installPermissions, makeStream, mic, mockPermissionStatus,
  recorders, setupDictationFixtures, TRANSCRIPT,
} from "./inline-dictation-fixtures"

setupDictationFixtures()

describe("InlineDictation effect lifecycle", () => {
  function activityFixture(overrides: Partial<Parameters<typeof InlineDictation>[0]> = {}) {
    const props = {
      mode: "internal_test" as const,
      value: "Typed draft",
      disabled: false,
      onBusyChange: vi.fn(),
      onValueChange: vi.fn(),
      onTranscribe: vi.fn().mockResolvedValue(TRANSCRIPT),
      ...overrides,
    }
    const ui = (mode: "visible" | "hidden") => (
      <Activity mode={mode}><InlineDictation {...props} /></Activity>
    )
    const view = render(ui("visible"))
    return {
      props,
      restore() {
        view.rerender(ui("hidden"))
        view.rerender(ui("visible"))
      },
    }
  }

  it("starts after Strict Mode reconnects effects", async () => {
    const stream = makeStream()
    installMedia(vi.fn(async () => stream))
    installPermissions(vi.fn(async () => mockPermissionStatus("granted")))
    render(<InlineDictation mode="internal_test" value="" disabled={false} onBusyChange={vi.fn()} onValueChange={vi.fn()} onTranscribe={vi.fn()} />, { reactStrictMode: true })

    await userEvent.setup().click(mic())

    expect(screen.getByRole("button", { name: "Stop recording" })).toBeInTheDocument()
    expect(stream.tracks[0].stop).not.toHaveBeenCalled()
  })

  it("releases an interrupted recording and clears the busy composer on restore", async () => {
    const stream = makeStream()
    installMedia(vi.fn().mockResolvedValueOnce(stream).mockResolvedValueOnce(makeStream()))
    installPermissions(vi.fn(async () => mockPermissionStatus("granted")))
    const { props, restore } = activityFixture()
    const user = userEvent.setup()
    await user.click(mic())
    expect(screen.getByRole("button", { name: "Stop recording" })).toBeInTheDocument()

    restore()

    expect(stream.tracks[0].stop).toHaveBeenCalledTimes(1)
    expect(props.onBusyChange).toHaveBeenLastCalledWith(false)
    expect(props.onValueChange).not.toHaveBeenCalled()
    expect(props.onTranscribe).not.toHaveBeenCalled()
    await user.click(mic())
    expect(screen.getByRole("button", { name: "Stop recording" })).toBeInTheDocument()
  })

  it("releases a pre-hide acquisition that resolves while a new attempt records", async () => {
    const pending = deferred<MediaStream>()
    const oldStream = makeStream()
    const newStream = makeStream()
    installMedia(vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValueOnce(newStream))
    installPermissions(vi.fn(async () => mockPermissionStatus("granted")))
    const { restore } = activityFixture()
    const user = userEvent.setup()
    await user.click(mic())
    expect(screen.getByText("Starting microphone…")).toBeInTheDocument()

    restore()
    await user.click(mic())
    await act(async () => pending.resolve(oldStream))

    expect(oldStream.tracks[0].stop).toHaveBeenCalledTimes(1)
    expect(newStream.tracks[0].stop).not.toHaveBeenCalled()
    expect(recorders).toHaveLength(1)
    expect(screen.getByRole("button", { name: "Stop recording" })).toBeInTheDocument()
  })

  it("discards a pre-hide transcription after restoring the composer", async () => {
    const pending = deferred<typeof TRANSCRIPT>()
    installMedia(vi.fn(async () => makeStream()))
    installPermissions(vi.fn(async () => mockPermissionStatus("granted")))
    const { props, restore } = activityFixture({ onTranscribe: vi.fn().mockReturnValue(pending.promise) })
    const user = userEvent.setup()
    await user.click(mic())
    await user.click(screen.getByRole("button", { name: "Stop recording" }))
    expect(screen.getByText("Transcribing…")).toBeInTheDocument()

    restore()
    await act(async () => pending.resolve(TRANSCRIPT))

    expect(props.onBusyChange).toHaveBeenLastCalledWith(false)
    expect(props.onValueChange).not.toHaveBeenCalled()
    expect(mic()).toBeInTheDocument()
  })

  it("keeps a completed transcript and its cancel action on restore", async () => {
    installMedia(vi.fn(async () => makeStream()))
    installPermissions(vi.fn(async () => mockPermissionStatus("granted")))
    const { props, restore } = activityFixture()
    const user = userEvent.setup()
    await user.click(mic())
    await user.click(screen.getByRole("button", { name: "Stop recording" }))
    expect(props.onValueChange).toHaveBeenLastCalledWith("Typed draft\nDictated line")

    restore()

    expect(screen.getByText("Transcript ready")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Cancel dictation" }))
    expect(props.onValueChange).toHaveBeenLastCalledWith("Typed draft")
    expect(mic()).toBeInTheDocument()
  })
})
