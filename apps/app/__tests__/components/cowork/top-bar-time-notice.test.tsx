import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"

import { TopBar } from "@/components/candidate/cowork/top-bar"

// L614: the notice line under the top bar at 5:00 and 1:00 left.

const FIVE = "5 minutes left. At 0:00 the task closes and submits your saved work."
const ONE = "1 minute left. At 0:00 the task closes and submits your saved work."
const NOW = new Date("2026-11-11T12:00:00Z")

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

function deadlineIn(seconds: number) {
  return new Date(NOW.getTime() + seconds * 1_000).toISOString()
}

function renderTopBar(props: Partial<React.ComponentProps<typeof TopBar>>) {
  vi.useFakeTimers()
  vi.setSystemTime(NOW)
  return render(
    <>
      <TopBar
        project="Meridian Home Supply"
        timeRemainingMinutes={30}
        workspaceMutable
        panelOpen
        onTogglePanel={() => {}}
        {...props}
      />
      <textarea aria-label="Ask the AI Assistant" />
    </>,
  )
}

function advance(seconds: number) {
  act(() => vi.advanceTimersByTime(seconds * 1_000))
}

function noticeText() {
  return screen.queryByRole("status")?.textContent ?? ""
}

describe("TopBar time notice", () => {
  it("shows the 5:00 line when the server-anchored timer reaches 5:00", () => {
    renderTopBar({ timeRemainingMinutes: 6, timeboxDeadlineAt: deadlineIn(5 * 60 + 2) })

    // The polite region is mounted before its text appears, so it is announced.
    expect(screen.getByRole("status")).toBeEmptyDOMElement()
    advance(1)
    expect(noticeText()).toBe("")
    advance(1)
    expect(screen.getByText("05:00")).toBeInTheDocument()
    const status = screen.getByRole("status")
    expect(status).toHaveTextContent(FIVE)
    expect(status).toHaveAttribute("aria-live", "polite")
  })

  it("keeps a closed line closed until the 1:00 line shows", () => {
    renderTopBar({ timeRemainingMinutes: 5, timeboxDeadlineAt: deadlineIn(5 * 60) })

    expect(noticeText()).toBe(FIVE)
    fireEvent.click(screen.getByRole("button", { name: "Close" }))
    expect(noticeText()).toBe("")
    expect(screen.queryByRole("button", { name: "Close" })).toBeNull()

    advance(4 * 60 - 1)
    expect(noticeText()).toBe("")
    advance(1)
    expect(noticeText()).toBe(ONE)
    expect(screen.getByRole("button", { name: "Close" })).toBeInTheDocument()
  })

  it("moves keyboard focus to the timer when the line is closed", () => {
    renderTopBar({ timeRemainingMinutes: 5, timeboxDeadlineAt: deadlineIn(4 * 60) })
    const close = screen.getByRole("button", { name: "Close" })
    close.focus()

    fireEvent.click(close)
    expect(document.activeElement).toBe(screen.getByText("4 minutes remaining").parentElement)
  })

  it("never takes focus from the composer", () => {
    renderTopBar({ timeRemainingMinutes: 6, timeboxDeadlineAt: deadlineIn(5 * 60 + 1) })
    const composer = screen.getByLabelText("Ask the AI Assistant")
    composer.focus()

    advance(1)
    expect(noticeText()).toBe(FIVE)
    expect(document.activeElement).toBe(composer)
  })

  it.each([
    ["the deadline is not anchored", { timeRemainingMinutes: 3, timeboxDeadlineAt: null }],
    ["the workspace is read-only", { timeRemainingMinutes: 3, timeboxDeadlineAt: deadlineIn(3 * 60), workspaceMutable: false }],
  ])("shows no line when %s", (_case, props) => {
    renderTopBar(props)

    advance(2)
    expect(noticeText()).toBe("")
  })

  it("shows no line when the session has no time limit", () => {
    renderTopBar({ timeRemainingMinutes: null, timeboxDeadlineAt: null })

    expect(noticeText()).toBe("")
  })

  it.each([
    [3 * 60, FIVE],
    [40, ONE],
  ])("shows the matching line at once on a load with %i s left", (seconds, text) => {
    renderTopBar({ timeRemainingMinutes: 3, timeboxDeadlineAt: deadlineIn(seconds) })

    expect(noticeText()).toBe(text)
  })

  it("hides the line at 0:00", () => {
    renderTopBar({ timeRemainingMinutes: 1, timeboxDeadlineAt: deadlineIn(2) })

    expect(noticeText()).toBe(ONE)
    advance(2)
    expect(screen.getByText("00:00")).toBeInTheDocument()
    expect(noticeText()).toBe("")
  })
})
