import { act, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { TurnProgress, type AssistantTurnItem, type TurnStep } from "@/components/candidate/cowork/turn-progress"

// An invented turn: three model calls, each followed by one tool call.
const T0 = Date.parse("2026-01-15T09:00:00.000Z")
const at = (seconds: number) => new Date(T0 + Math.round(seconds * 1000)).toISOString()

const model = (heading: string | null, start: number, end: number | null): TurnStep => ({
  kind: "model",
  heading,
  started_at: at(start),
  ended_at: end === null ? null : at(end),
})
const tool = (label: string, start: number, end: number | null): TurnStep => ({
  kind: "tool",
  label,
  started_at: at(start),
  ended_at: end === null ? null : at(end),
})

const FIRST_TWO_CALLS: TurnStep[] = [
  model("Outlining the budget note", 0, 5.2),
  tool("Read Budget note", 5.2, 5.28),
  model("Checking the cost table", 5.28, 11.7),
  tool("Read Cost table", 11.7, 11.76),
]
const SUMMARY_RUNNING = model("Writing the summary", 11.76, null)
const ALL_CALLS: TurnStep[] = [
  ...FIRST_TWO_CALLS,
  model("Writing the summary", 11.76, 95.3),
  tool("Proposed changes to Budget note", 95.3, 95.41),
]

function turnItem(outcome: AssistantTurnItem["outcome"], endSeconds: number, steps: TurnStep[]): AssistantTurnItem {
  return {
    kind: "assistant_turn",
    stream_position: 4,
    assistant_turn_id: "turn-0001",
    request_message_id: "msg-0001",
    started_at: at(0),
    ended_at: at(endSeconds),
    outcome,
    steps,
  }
}

const header = () => screen.getByRole("button")
// The header words and time, whether the header is a button or plain text.
const headerLine = () => screen.getByText(/^(Thinking|Worked for|Stopped|Failed)/)
const rows = () => within(screen.getByRole("list")).getAllByRole("listitem")

describe("TurnProgress while the turn runs", () => {
  beforeEach(() => {
    vi.useFakeTimers()
  })
  afterEach(() => {
    // Restore spies first. A spy on the faked setInterval restores the fake;
    // restored after useRealTimers, it would leave the dead fake on globalThis
    // for every later file in this worker (isolate: false).
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it("shows Thinking with the total turn time right after Send, with nothing to open", () => {
    vi.setSystemTime(T0)
    render(<TurnProgress mode="live" startedAt={T0} steps={[]} />)

    expect(headerLine()).toHaveTextContent("Thinking · 0s")
    expect(screen.queryByRole("button")).toBeNull()
    act(() => vi.advanceTimersByTime(3000))
    expect(headerLine()).toHaveTextContent("Thinking · 3s")
  })

  it("shows Thinking, not the last label, once the last step has ended", () => {
    vi.setSystemTime(T0 + 6_000)
    render(<TurnProgress mode="live" startedAt={T0} steps={[model("Outlining the budget note", 0, 5.2)]} />)

    expect(header()).toHaveTextContent("Thinking · 6s")
  })

  it("counts each new current model step from its own start", () => {
    vi.setSystemTime(T0 + 5_000)
    const outlining = model("Outlining the budget note", 0, null)
    const { rerender } = render(<TurnProgress mode="live" startedAt={T0} steps={[outlining]} />)
    fireEvent.click(header())
    act(() => vi.advanceTimersByTime(1000))

    rerender(
      <TurnProgress
        mode="live"
        startedAt={T0}
        steps={[{ ...outlining, ended_at: at(5.2) }, FIRST_TWO_CALLS[1], model("Checking the cost table", 5.28, null)]}
      />,
    )
    act(() => vi.advanceTimersByTime(3000))
    expect(rows()[2]).toHaveTextContent("Checking the cost table · 3s")
  })

  it("runs one clock for the header and the running model row", () => {
    vi.setSystemTime(T0 + 57_300)
    const setIntervalSpy = vi.spyOn(globalThis, "setInterval")
    render(<TurnProgress mode="live" startedAt={T0} steps={[...FIRST_TWO_CALLS, SUMMARY_RUNNING]} />)
    fireEvent.click(header())

    expect(setIntervalSpy).toHaveBeenCalledTimes(1)
    act(() => vi.advanceTimersByTime(1000))
    expect(header()).toHaveTextContent("Writing the summary · 58s")
    expect(rows()[4]).toHaveTextContent("Writing the summary · 46s")
  })

  it("keeps the header a focused, open button when a stop interrupts the first model call", () => {
    vi.setSystemTime(T0 + 3_000)
    const outlining = model("Outlining the budget note", 0, null)
    const { rerender } = render(<TurnProgress mode="live" startedAt={T0} steps={[outlining]} />)
    fireEvent.click(header())
    header().focus()

    rerender(<TurnProgress mode="done" item={turnItem("stopped", 3.4, [outlining])} />)
    expect(header()).toHaveTextContent("Stopped · 3s")
    expect(header()).toHaveAttribute("aria-expanded", "true")
    expect(header()).toHaveFocus()
    expect(rows().map((row) => row.textContent)).toEqual(["Outlining the budget note · 3s · stopped"])
  })

  it("keeps the timeline open and the header focused when the turn ends", () => {
    vi.setSystemTime(T0 + 57_300)
    const { rerender } = render(
      <TurnProgress mode="live" startedAt={T0} steps={[...FIRST_TWO_CALLS, SUMMARY_RUNNING]} />,
    )
    fireEvent.click(header())
    header().focus()

    rerender(<TurnProgress mode="done" item={turnItem("completed", 95.6, ALL_CALLS)} />)
    expect(header()).toHaveTextContent("Worked for 1m 36s")
    expect(header()).toHaveAttribute("aria-expanded", "true")
    expect(header()).toHaveFocus()
    expect(rows()).toHaveLength(6)
  })

  it("shows zero for a current step that starts after the client clock", () => {
    vi.setSystemTime(T0 + 3_000)
    render(<TurnProgress mode="live" startedAt={T0} steps={[model(null, 5, null)]} />)
    fireEvent.click(header())

    expect(rows()[0]).toHaveTextContent("Thinking · 0s")
  })

  it("fails on an invalid current-step timestamp instead of showing NaN", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    const broken = { ...SUMMARY_RUNNING, started_at: "not a date" }

    expect(() => render(<TurnProgress mode="live" startedAt={T0} steps={[broken]} />)).toThrow(
      "Turn progress has an invalid step started_at",
    )
  })

  it("counts the header from the turn start and the row from the step start", () => {
    // The model step began 10 s after the Send or Retry click.
    vi.setSystemTime(T0 + 12_000)
    render(<TurnProgress mode="live" startedAt={T0} steps={[model(null, 10, null)]} />)

    expect(header()).toHaveTextContent("Thinking · 12s")
    fireEvent.click(header())
    expect(rows().map((row) => row.textContent)).toEqual(["Thinking · 2s"])
  })

  it("shows the running model step's heading", () => {
    vi.setSystemTime(T0 + 57_300)
    render(<TurnProgress mode="live" startedAt={T0} steps={[...FIRST_TWO_CALLS, SUMMARY_RUNNING]} />)

    expect(header()).toHaveTextContent("Writing the summary · 57s")
    act(() => vi.advanceTimersByTime(1000))
    expect(header()).toHaveTextContent("Writing the summary · 58s")
  })

  it("shows the running tool step's label, with no time on its row", () => {
    vi.setSystemTime(T0 + 11_740)
    const steps = [...FIRST_TWO_CALLS.slice(0, 3), tool("Reading Cost table", 11.7, null)]
    render(<TurnProgress mode="live" startedAt={T0} steps={steps} />)

    expect(header()).toHaveTextContent("Reading Cost table · 11s")
    fireEvent.click(header())
    expect(rows()[3].textContent).toBe("Reading Cost table")
  })

  it("opens a timeline with the current step highlighted and ticking", () => {
    vi.setSystemTime(T0 + 57_300)
    render(<TurnProgress mode="live" startedAt={T0} steps={[...FIRST_TWO_CALLS, SUMMARY_RUNNING]} />)
    fireEvent.click(header())

    expect(rows().map((row) => row.textContent)).toEqual([
      "Outlining the budget note · 5s",
      "Read Budget note · 0.1s",
      "Checking the cost table · 6s",
      "Read Cost table · 0.1s",
      "Writing the summary · 45s",
    ])
    const current = rows().filter((row) => row.getAttribute("aria-current") === "step")
    expect(current).toHaveLength(1)
    expect(current[0]).toHaveTextContent("Writing the summary")
    expect(current[0].querySelector(".bg-\\[var\\(--color-accent\\)\\]")).not.toBeNull()
    for (const row of rows().slice(0, 4)) {
      expect(row.querySelector(".bg-\\[var\\(--color-accent\\)\\]")).toBeNull()
    }

    act(() => vi.advanceTimersByTime(1000))
    expect(rows()[4]).toHaveTextContent("Writing the summary · 46s")
    expect(rows()[0]).toHaveTextContent("Outlining the budget note · 5s")
  })

  it("announces only the header words and hides the timers", () => {
    vi.setSystemTime(T0 + 57_300)
    render(<TurnProgress mode="live" startedAt={T0} steps={[...FIRST_TWO_CALLS, SUMMARY_RUNNING]} />)

    // aria-hidden time is left out of the button's accessible name.
    expect(screen.getByRole("button", { name: "Writing the summary" })).toHaveAttribute(
      "aria-expanded",
      "false",
    )
    expect(screen.getByText("· 57s", { exact: false })).toHaveAttribute("aria-hidden", "true")
    expect(screen.queryByRole("list")).toBeNull()

    fireEvent.click(header())
    expect(header()).toHaveAttribute("aria-expanded", "true")
    const list = screen.getByRole("list")
    expect(list.closest("[aria-live]")).toHaveAttribute("aria-live", "off")
    expect(within(rows()[4]).getByText("· 45s", { exact: false })).toHaveAttribute("aria-hidden", "true")

    fireEvent.click(header())
    expect(header()).toHaveAttribute("aria-expanded", "false")
    expect(screen.queryByRole("list")).toBeNull()
  })
})

describe("TurnProgress after the turn ends", () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it("shows the completed turn's total work time and its finished steps", () => {
    render(<TurnProgress mode="done" item={turnItem("completed", 95.6, ALL_CALLS)} />)

    expect(screen.getByRole("button", { name: "Worked for 1m 36s" })).toHaveAttribute("aria-expanded", "false")
    fireEvent.click(header())
    expect(rows().map((row) => row.textContent)).toEqual([
      "Outlining the budget note · 5s",
      "Read Budget note · 0.1s",
      "Checking the cost table · 6s",
      "Read Cost table · 0.1s",
      "Writing the summary · 84s",
      "Proposed changes to Budget note · 0.1s",
    ])
    expect(rows().some((row) => row.hasAttribute("aria-current"))).toBe(false)
  })

  it("shows the model step still running at Stop with its time up to the stop", () => {
    render(<TurnProgress mode="done" item={turnItem("stopped", 57.6, [...FIRST_TWO_CALLS, SUMMARY_RUNNING])} />)

    expect(header()).toHaveTextContent("Stopped · 58s")
    expect(screen.getByRole("button", { name: "Stopped" })).toBeInTheDocument()
    fireEvent.click(header())
    expect(rows()).toHaveLength(5)
    expect(rows()[4].textContent).toBe("Writing the summary · 45s · stopped")
    expect(rows().some((row) => row.hasAttribute("aria-current"))).toBe(false)
  })

  it("shows the tool step still running at Stop with no time", () => {
    const steps = [...FIRST_TWO_CALLS.slice(0, 3), tool("Read Cost table", 11.7, null)]
    render(<TurnProgress mode="done" item={turnItem("stopped", 11.8, steps)} />)

    fireEvent.click(header())
    expect(rows()[3].textContent).toBe("Read Cost table · stopped")
  })

  it("shows a failed turn's time and the step the failure interrupted", () => {
    render(<TurnProgress mode="done" item={turnItem("failed", 38, [...FIRST_TWO_CALLS, SUMMARY_RUNNING])} />)

    expect(header()).toHaveTextContent("Failed · 38s")
    expect(screen.getByRole("button", { name: "Failed" })).toBeInTheDocument()
    fireEvent.click(header())
    expect(rows()[4].textContent).toBe("Writing the summary · 26s · failed")
  })

  it("shows the header as text when the turn ended with no step", () => {
    render(<TurnProgress mode="done" item={turnItem("stopped", 2.4, [])} />)

    expect(headerLine()).toHaveTextContent("Stopped · 2s")
    expect(screen.queryByRole("button")).toBeNull()
  })

  it("shows zero for reversed server timestamps", () => {
    const item = { ...turnItem("completed", 0, [tool("Read Cost table", 11.76, 11.7)]), ended_at: at(-2) }
    render(<TurnProgress mode="done" item={item} />)

    expect(header()).toHaveTextContent("Worked for 0s")
    fireEvent.click(header())
    expect(rows().map((row) => row.textContent)).toEqual(["Read Cost table · 0.0s"])
  })

  it("fails on an invalid terminal timestamp instead of showing NaN", () => {
    vi.spyOn(console, "error").mockImplementation(() => {})
    const item = { ...turnItem("completed", 95.6, ALL_CALLS), ended_at: "not a date" }

    expect(() => render(<TurnProgress mode="done" item={item} />)).toThrow("Turn progress has an invalid ended_at")
  })

  it("shows Thinking for model steps from turns without headings", () => {
    const steps = ALL_CALLS.map((step) => (step.kind === "model" ? { ...step, heading: null } : step))
    render(<TurnProgress mode="done" item={turnItem("completed", 95.6, steps)} />)

    fireEvent.click(header())
    expect(rows().map((row) => row.textContent)).toEqual([
      "Thinking · 5s",
      "Read Budget note · 0.1s",
      "Thinking · 6s",
      "Read Cost table · 0.1s",
      "Thinking · 84s",
      "Proposed changes to Budget note · 0.1s",
    ])
  })
})
