import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react"

import {
  deferred,
  FIRST,
  fileApi,
  paused,
  refusal,
  running,
  setup,
  typeInFirst,
  type Clock,
} from "@/__tests__/components/cowork/timebox-pause-fixtures"

// L743: the pause button beside the timer, the paused page, and Resume. The
// server owns the clock: the page shows its seconds left, and after Resume the
// top bar counts down from the new deadline.

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(cleanup)

describe("Cowork Workspace timer pause", () => {
  it("shows a pause button beside a running timer and none before the deadline is set", async () => {
    setup({ clocks: [{ ...running(), timebox_deadline_at: null }, running()] })
    await screen.findByText("Ranked ad-set table — ROAS, CPA, spend share")
    expect(screen.queryByRole("button", { name: "Pause timer" })).toBeNull()
  })

  it("pauses into a page of its own that shows the server's time left", async () => {
    const pause = deferred<Clock>()
    const pauseTimebox = vi.fn(() => pause.promise)
    setup({ clocks: [running()], api: { pauseTimebox, resumeTimebox: vi.fn() } })

    fireEvent.click(await screen.findByRole("button", { name: "Pause timer" }))
    expect(await screen.findByText("Pausing…")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Pause timer" })).toBeDisabled()

    await act(async () => pause.resolve(paused(2472)))
    const page = await screen.findByRole("dialog", { name: "Paused" })
    expect(page).toHaveTextContent("41:12")
    expect(page).toHaveTextContent("Time left")
    expect(page).toHaveTextContent("The timer is stopped. Your work is saved.")
    expect(screen.getByRole("button", { name: "Resume" })).toHaveFocus()
    // The workspace stays mounted under the page, out of reach.
    expect(screen.queryByRole("region", { name: "Candidate workspace" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Pause timer" })).toBeNull()
  })

  it("resumes and counts down from the new deadline", async () => {
    const resume = deferred<Clock>()
    const resumeTimebox = vi.fn(() => resume.promise)
    setup({ clocks: [paused(2472)], api: { pauseTimebox: vi.fn(), resumeTimebox } })

    fireEvent.click(await screen.findByRole("button", { name: "Resume" }))
    expect(await screen.findByRole("button", { name: "Resuming…" })).toBeDisabled()

    await act(async () => resume.resolve(running(2472)))
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Paused" })).toBeNull())
    expect(screen.getByText(/^41:1[0-2]$/)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Pause timer" })).toHaveFocus()
  })

  it("keeps the paused page and says so when the timer does not resume", async () => {
    setup({ clocks: [paused()], api: { pauseTimebox: vi.fn(), resumeTimebox: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) } })

    fireEvent.click(await screen.findByRole("button", { name: "Resume" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("The timer did not resume. Try again.")
    expect(screen.getByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Resume" })).toBeEnabled()
  })

  it("stays unpaused when the server refuses during an assistant turn", async () => {
    setup({ clocks: [running()], api: { pauseTimebox: vi.fn().mockRejectedValue(refusal("assistant_turn_in_progress")), resumeTimebox: vi.fn() } })

    fireEvent.click(await screen.findByRole("button", { name: "Pause timer" }))

    expect(await screen.findByText("The timer did not pause. Try again.")).toBeInTheDocument()
    expect(screen.queryByRole("dialog", { name: "Paused" })).toBeNull()
  })

  it("disables the pause button while an assistant turn runs", async () => {
    const getWorkspaceConversation = vi.fn().mockResolvedValue({
      active_turn: { assistant_turn_id: "turn-1", request_message_id: "msg-request", started_at: "2026-12-13T15:00:00Z", activity: [], progress: { steps: [] } },
      items: [],
    })
    setup({ clocks: [running()], api: { getWorkspaceConversation, pauseTimebox: vi.fn(), resumeTimebox: vi.fn() } })

    await waitFor(() => expect(screen.getByRole("button", { name: "Pause timer" })).toBeDisabled())
  })

  it("shows the paused page at once on a reload while paused, before the first poll answers", () => {
    setup({
      clocks: [paused()],
      api: { getWorkspaceProgress: vi.fn(() => new Promise<never>(() => {})), pauseTimebox: vi.fn(), resumeTimebox: vi.fn() },
      initialTimebox: paused(2472),
    })

    expect(screen.getByRole("dialog", { name: "Paused" })).toHaveTextContent("41:12")
  })

  it("shows the paused page when a poll reports a pause from another tab", async () => {
    const { nextClock } = setup({ clocks: [running(), paused(1800)], api: { pauseTimebox: vi.fn(), resumeTimebox: vi.fn() } })
    await screen.findByRole("button", { name: "Pause timer" })

    await nextClock()

    expect(await screen.findByRole("dialog", { name: "Paused" })).toHaveTextContent("30:00")
  })

  it("re-reads and shows the paused page, not an error, when a send is refused as paused", async () => {
    const postWorkspaceMessage = vi.fn().mockRejectedValue(refusal("candidate_session_paused"))
    const { getWorkspaceProgress, moveClock } = setup({ clocks: [running(), paused()], api: { postWorkspaceMessage, pauseTimebox: vi.fn(), resumeTimebox: vi.fn() } })
    await screen.findByRole("button", { name: "Pause timer" })
    const polls = getWorkspaceProgress.mock.calls.length
    moveClock()

    const composer = screen.getByLabelText("Ask the AI Assistant")
    fireEvent.change(composer, { target: { value: "Draft the email" } })
    fireEvent.keyDown(composer, { key: "Enter" })

    expect(await screen.findByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(getWorkspaceProgress.mock.calls.length).toBeGreaterThan(polls)
    expect(screen.queryByText("The workspace request could not be completed.")).toBeNull()
  })

  it("saves the open draft before it pauses", async () => {
    const saveWorkspaceArtifactRevision = vi.fn().mockResolvedValue({ artifact: FIRST })
    const api = fileApi({ saveWorkspaceArtifactRevision })
    setup({ clocks: [running()], api })
    await typeInFirst("Typed before the pause")

    fireEvent.click(screen.getByRole("button", { name: "Pause timer" }))

    expect(await screen.findByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(saveWorkspaceArtifactRevision.mock.invocationCallOrder[0]).toBeLessThan(
      (api.pauseTimebox as ReturnType<typeof vi.fn>).mock.invocationCallOrder[0],
    )
  })

  it("stays unpaused when the draft does not save, and the file pane shows why", async () => {
    const api = fileApi({ saveWorkspaceArtifactRevision: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) })
    setup({ clocks: [running()], api })
    await typeInFirst("Typed before the pause")

    fireEvent.click(screen.getByRole("button", { name: "Pause timer" }))

    await waitFor(() => expect(screen.getByRole("button", { name: "Pause timer" })).toBeEnabled())
    expect(api.pauseTimebox).not.toHaveBeenCalled()
    expect(screen.queryByRole("dialog", { name: "Paused" })).toBeNull()
    expect(screen.getByRole("textbox", { name: "Work for first.txt" })).toHaveValue("Typed before the pause")
    expect(screen.getByRole("button", { name: /Retry Save/ })).toBeInTheDocument()
  })

  it("shows why the draft did not save when the pause is pressed with History open", async () => {
    const api = fileApi({ saveWorkspaceArtifactRevision: vi.fn().mockRejectedValue(new TypeError("Failed to fetch")) })
    setup({ clocks: [running()], api })
    await typeInFirst("Typed before the pause")
    fireEvent.click(screen.getByRole("button", { name: "History" }))

    fireEvent.click(screen.getByRole("button", { name: "Pause timer" }))

    expect(await screen.findByRole("button", { name: /Retry Save/ })).toBeInTheDocument()
    expect(screen.getByRole("textbox", { name: "Work for first.txt" })).toHaveValue("Typed before the pause")
    expect(api.pauseTimebox).not.toHaveBeenCalled()
  })

  it("disables the pause button while a file save runs", async () => {
    const save = deferred<{ artifact: typeof FIRST }>()
    setup({ clocks: [running()], api: fileApi({ saveWorkspaceArtifactRevision: vi.fn(() => save.promise) }) })
    await typeInFirst("Typed")

    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await waitFor(() => expect(screen.getByRole("button", { name: "Pause timer" })).toBeDisabled())
    await act(async () => save.resolve({ artifact: FIRST }))
    await waitFor(() => expect(screen.getByRole("button", { name: "Pause timer" })).toBeEnabled())
  })

  it("re-reads and shows the paused page, not a save error, when a save is refused as paused", async () => {
    const { moveClock } = setup({
      clocks: [running(), paused()],
      api: fileApi({ saveWorkspaceArtifactRevision: vi.fn().mockRejectedValue(refusal("candidate_session_paused")) }),
    })
    await typeInFirst("Typed in a tab that missed the pause")
    moveClock()

    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    expect(await screen.findByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(screen.getByRole("textbox", { hidden: true, name: "Work for first.txt" })).toHaveValue("Typed in a tab that missed the pause")
    expect(screen.queryByRole("alert", { hidden: true })).toBeNull()
  })

  it("re-reads and shows no strip when a view record is refused as paused", async () => {
    const recordWorkspaceArtifactView = vi.fn().mockRejectedValue(refusal("candidate_session_paused"))
    const { moveClock } = setup({ clocks: [running(), paused()], api: fileApi({ recordWorkspaceArtifactView }) })
    fireEvent.click(await screen.findByRole("button", { name: "Open first.txt" }))
    moveClock()

    fireEvent.click(await screen.findByRole("button", { name: "History" }))
    fireEvent.click(screen.getByRole("button", { name: "History" }))

    expect(await screen.findByRole("dialog", { name: "Paused" })).toBeInTheDocument()
    expect(recordWorkspaceArtifactView).toHaveBeenCalled()
    expect(screen.queryByText("The view could not be recorded.")).toBeNull()
  })
})
