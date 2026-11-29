import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { useLayoutEffect } from "react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { useCandidateTelemetry } from "@/hooks/use-candidate-telemetry"
import { CandidateApiClient } from "@/lib/aiw/candidate-client"

const start = Date.parse("2026-09-07T12:00:00Z")
const api = { ingestEvents: vi.fn().mockResolvedValue({ accepted: 1 }) }

function Harness({ running = true }: { running?: boolean }) {
  const onPasteCapture = useCandidateTelemetry({ api, sessionId: "session-1", running, deadline: new Date(start + 1800000).toISOString(), timeLimitMinutes: 30 })
  return <section onPasteCapture={onPasteCapture}><textarea aria-label="editor" data-telemetry-target="editor" /></section>
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(start + 1000)
  api.ingestEvents.mockClear()
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" })
  vi.spyOn(document, "hasFocus").mockReturnValue(true)
})
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers() })

it("posts once per visibility transition and removes listeners on unmount", () => {
  const { unmount } = render(<Harness />)
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" })
  fireEvent(document, new Event("visibilitychange"))
  fireEvent(document, new Event("visibilitychange"))
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" })
  fireEvent(document, new Event("visibilitychange"))
  expect(api.ingestEvents.mock.calls).toEqual([
    [[{ event_type: "tab_visibility_changed", payload: { state: "hidden", at_ms_from_start: 1000 } }]],
    [[{ event_type: "tab_visibility_changed", payload: { state: "visible", at_ms_from_start: 1000 } }]],
  ])
  unmount()
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" })
  fireEvent(document, new Event("visibilitychange"))
  expect(api.ingestEvents).toHaveBeenCalledTimes(2)
})

it("coalesces focus flapping and cancels pending focus work when the attempt stops", () => {
  const { rerender } = render(<Harness />)
  fireEvent(window, new Event("blur"))
  act(() => vi.advanceTimersByTime(100))
  fireEvent(window, new Event("focus"))
  act(() => vi.advanceTimersByTime(500))
  expect(api.ingestEvents).not.toHaveBeenCalled()
  fireEvent(window, new Event("blur"))
  act(() => vi.advanceTimersByTime(500))
  expect(api.ingestEvents).toHaveBeenCalledWith([{ event_type: "window_focus_changed", payload: { state: "blurred", at_ms_from_start: 1600 } }])
  fireEvent(window, new Event("focus"))
  rerender(<Harness running={false} />)
  act(() => vi.advanceTimersByTime(500))
  expect(api.ingestEvents).toHaveBeenCalledTimes(1)
})

// CoworkWorkspace is uncompiled ("use no memo") and builds a new CandidateApiClient on every render.
function WorkspaceHarness({ sessionId = "session-1" }: { sessionId?: string }) {
  const api = new CandidateApiClient(sessionId)
  useCandidateTelemetry({ api, sessionId, running: true, deadline: new Date(start + 1800000).toISOString(), timeLimitMinutes: 30 })
  return null
}

it("keeps a pending blur when the workspace re-renders inside the debounce", () => {
  const ingestEvents = vi.spyOn(CandidateApiClient.prototype, "ingestEvents").mockResolvedValue({ accepted: 1 })
  const { rerender } = render(<WorkspaceHarness />)
  vi.mocked(document.hasFocus).mockReturnValue(false)
  fireEvent(window, new Event("blur"))
  act(() => vi.advanceTimersByTime(100))
  // A workspace poll flips isFetching and re-renders CoworkWorkspace.
  rerender(<WorkspaceHarness />)
  act(() => vi.advanceTimersByTime(500))
  expect(ingestEvents).toHaveBeenCalledWith([{ event_type: "window_focus_changed", payload: { state: "blurred", at_ms_from_start: 1000 } }])
})

it("cancels a pending blur when the workspace switches to another session", () => {
  const ingestEvents = vi.spyOn(CandidateApiClient.prototype, "ingestEvents").mockResolvedValue({ accepted: 1 })
  const { rerender } = render(<WorkspaceHarness sessionId="session-a" />)
  vi.mocked(document.hasFocus).mockReturnValue(false)
  fireEvent(window, new Event("blur"))
  act(() => vi.advanceTimersByTime(100))
  rerender(<WorkspaceHarness sessionId="session-b" />)
  act(() => vi.advanceTimersByTime(500))
  expect(ingestEvents).not.toHaveBeenCalled()
})

// Layout effects run after the commit and before the old Effect cleanup, so
// this fires a debounce timer that is overdue when the session switch commits.
function FireTimersOnSwitch({ sessionId }: { sessionId: string }) {
  useLayoutEffect(() => { if (sessionId === "session-b") vi.advanceTimersByTime(500) }, [sessionId])
  return null
}

it("does not post a pending blur to the next session before the old Effect cleans up", () => {
  const ingestEvents = vi.spyOn(CandidateApiClient.prototype, "ingestEvents").mockResolvedValue({ accepted: 1 })
  const view = (sessionId: string) => <><WorkspaceHarness sessionId={sessionId} /><FireTimersOnSwitch sessionId={sessionId} /></>
  const { rerender } = render(view("session-a"))
  vi.mocked(document.hasFocus).mockReturnValue(false)
  fireEvent(window, new Event("blur"))
  act(() => vi.advanceTimersByTime(100))
  rerender(view("session-b"))
  expect(ingestEvents).not.toHaveBeenCalled()
})

it("captures editor metadata, deduplicates bursts, and stops at the deadline", () => {
  render(<Harness />)
  const paste = () => fireEvent.paste(screen.getByRole("textbox"), { clipboardData: { getData: () => "one\r\ntwo" } })
  paste(); paste()
  expect(api.ingestEvents).toHaveBeenCalledOnce()
  expect(api.ingestEvents).toHaveBeenCalledWith([{ event_type: "candidate_paste", payload: { target: "editor", chars: 8, lines: 2, at_ms_from_start: 1000 } }])
  vi.setSystemTime(start + 1800000)
  paste()
  expect(api.ingestEvents).toHaveBeenCalledOnce()
})

it("does not intercept paste or show a telemetry failure, and ignores read-only fields", async () => {
  api.ingestEvents.mockRejectedValueOnce(new Error("transport unavailable"))
  render(<Harness />)
  const editor = screen.getByRole("textbox")
  const accepted = fireEvent.paste(editor, { clipboardData: { getData: () => "draft" } })
  expect(accepted).toBe(true)
  await act(async () => {})
  expect(screen.queryByRole("alert")).not.toBeInTheDocument()
  editor.setAttribute("readonly", "")
  act(() => vi.advanceTimersByTime(500))
  fireEvent.paste(editor, { clipboardData: { getData: () => "readonly text" } })
  expect(api.ingestEvents).toHaveBeenCalledOnce()
})
