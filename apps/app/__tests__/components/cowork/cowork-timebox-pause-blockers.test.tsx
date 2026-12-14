import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react"

import { FakeRecorder, makeStream, recorders, TRANSCRIPT } from "@/__tests__/components/cowork/inline-dictation-fixtures"
import { deferred, FIRST, fileApi, paused, refusal, running, setup, typeInFirst } from "@/__tests__/components/cowork/timebox-pause-fixtures"
import { served } from "@/__tests__/factories/server-format"
import type { CoworkSubmitResult } from "@/components/candidate/cowork/submit-deliverables"

// L743: what holds the pause button, what a pause holds, and the workspace's
// dialogs once a pause lands.

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

const originalMediaDevices = Object.getOwnPropertyDescriptor(navigator, "mediaDevices")

beforeEach(() => {
  recorders.length = 0
  vi.stubGlobal("MediaRecorder", FakeRecorder)
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia: vi.fn(async () => makeStream()) },
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  if (originalMediaDevices) Object.defineProperty(navigator, "mediaDevices", originalMediaDevices)
  else Reflect.deleteProperty(navigator, "mediaDevices")
})

// By label: an open modal marks the rest of the page aria-hidden.
const pauseButton = () => screen.findByLabelText("Pause timer")
const submitButton = () => screen.getByRole("button", { name: "Submit" })
// Submit waits for the workspace load.
const submitReady = () => waitFor(() => expect(submitButton()).toBeEnabled())

describe("the pause button while a dictation runs", () => {
  it("is disabled while the dictation records and transcribes", async () => {
    const transcription = deferred<typeof TRANSCRIPT>()
    setup({
      clocks: [running()],
      dictationMode: "internal_test",
      api: fileApi({ transcribeWorkspaceDictation: vi.fn(() => transcription.promise) }),
    })
    expect(await pauseButton()).toBeEnabled()

    fireEvent.click(await screen.findByRole("button", { name: "Start dictation" }))
    expect(await screen.findByText("Recording…")).toBeInTheDocument()
    expect(await pauseButton()).toBeDisabled()

    fireEvent.click(screen.getByRole("button", { name: "Stop recording" }))
    await waitFor(() => expect(screen.queryByText("Recording…")).toBeNull())
    expect(await pauseButton()).toBeDisabled()

    await act(async () => transcription.resolve(TRANSCRIPT))
    expect(await screen.findByText("Transcript ready")).toBeInTheDocument()
    expect(await pauseButton()).toBeEnabled()
  })

  it("re-reads and shows the paused page when another tab paused before the upload", async () => {
    const transcription = deferred<typeof TRANSCRIPT>()
    const { getWorkspaceProgress, moveClock } = setup({
      clocks: [running(), paused(1800)],
      dictationMode: "internal_test",
      api: fileApi({ transcribeWorkspaceDictation: vi.fn(() => transcription.promise) }),
    })
    fireEvent.click(await screen.findByRole("button", { name: "Start dictation" }))
    fireEvent.click(await screen.findByRole("button", { name: "Stop recording" }))
    const reads = getWorkspaceProgress.mock.calls.length

    moveClock()
    await act(async () => transcription.reject(refusal("candidate_session_paused")))

    await waitFor(() => expect(getWorkspaceProgress.mock.calls.length).toBeGreaterThan(reads))
    expect(await screen.findByRole("heading", { name: "Paused" })).toBeInTheDocument()
  })
})

describe("the pause button while a submit runs", () => {
  it("is disabled from Submit now until the submit answers", async () => {
    const submit = deferred<CoworkSubmitResult>()
    setup({ clocks: [running()], api: fileApi({}), linked: true, onSubmit: () => submit.promise })
    await submitReady()
    expect(await pauseButton()).toBeEnabled()

    fireEvent.click(submitButton())
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))
    expect(await pauseButton()).toBeDisabled()

    await act(async () => submit.resolve({ ok: false, error: "Temporary failure" }))
    expect(await pauseButton()).toBeEnabled()
  })
})

describe("a submit refused because another tab paused", () => {
  it("shows the paused page and no error", async () => {
    const submit = deferred<CoworkSubmitResult>()
    const { moveClock } = setup({ clocks: [running(), paused(1800)], api: fileApi({}), linked: true, onSubmit: () => submit.promise })
    await submitReady()
    fireEvent.click(submitButton())
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))

    moveClock()
    await act(async () => submit.resolve({ ok: false, error: "candidate_session_submit_paused" }))

    expect(await screen.findByRole("heading", { name: "Paused" })).toBeInTheDocument()
    expect(screen.queryByText(/candidate_session_submit_paused/)).toBeNull()
    expect(screen.queryByRole("alert")).toBeNull()
  })
})

describe("Submit while a pause is pending", () => {
  it("is disabled from the pause click until the pause answers", async () => {
    const pausing = deferred<ReturnType<typeof paused>>()
    setup({ clocks: [running()], api: fileApi({ pauseTimebox: vi.fn(() => pausing.promise) }), linked: true, onSubmit: vi.fn() })
    await submitReady()

    fireEvent.click(await pauseButton())
    expect(await screen.findByText("Pausing…")).toBeInTheDocument()
    expect(submitButton()).toBeDisabled()

    await act(async () => pausing.resolve(paused()))
    expect(await screen.findByRole("heading", { name: "Paused" })).toBeInTheDocument()
  })
})

describe("an open dialog when a poll brings the pause", () => {
  it("leaves only the paused page on screen", async () => {
    const { nextClock } = setup({ clocks: [running(), paused(1800)], api: fileApi({}), linked: true, onSubmit: vi.fn() })
    await submitReady()
    fireEvent.click(submitButton())
    expect(await screen.findByRole("alertdialog", { name: "Submit your deliverables?" })).toBeInTheDocument()

    await nextClock()

    expect(await screen.findByRole("heading", { name: "Paused" })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
    expect(screen.getAllByRole("dialog")).toHaveLength(1)
  })
})

describe("the file-switch prompt when a poll brings the pause", () => {
  it("stays off the paused page and shows again after Resume", async () => {
    const second = served({
      ...FIRST,
      artifact_id: "artifact-second",
      title: "second.txt",
      latest_revision_id: "artifact-second-revision",
      latest_revision: {
        ...FIRST.latest_revision!,
        revision_id: "artifact-second-revision",
        artifact_id: "artifact-second",
        content: "Contents of second.txt",
        metadata: { path: "outputs/second.txt", content_mode: "full" },
      },
    })
    const { nextClock } = setup({
      clocks: [running(), paused(1800)],
      api: fileApi({
        listWorkspaceArtifacts: vi.fn().mockResolvedValue({ items: [FIRST, second] }),
        getWorkspaceArtifact: vi.fn((artifactId: string) => Promise.resolve(artifactId === second.artifact_id ? second : FIRST)),
        resumeTimebox: vi.fn().mockResolvedValue(running(1800)),
        // A file opens for editing only where a save can run.
        saveWorkspaceArtifactRevision: vi.fn(),
      }),
    })
    await typeInFirst("Typed")
    fireEvent.click(screen.getByRole("button", { name: "Open second.txt" }))
    expect(await screen.findByRole("alertdialog", { name: "Discard unsaved changes?" })).toBeInTheDocument()

    await nextClock()
    expect(await screen.findByRole("heading", { name: "Paused" })).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())

    fireEvent.click(screen.getByRole("button", { name: "Resume" }))
    expect(await screen.findByRole("alertdialog", { name: "Discard unsaved changes?" })).toBeInTheDocument()
  })
})
