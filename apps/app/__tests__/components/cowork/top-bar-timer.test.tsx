import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"

import { TopBar } from "@/components/candidate/cowork/top-bar"

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

function renderTopBar(props: Partial<React.ComponentProps<typeof TopBar>>) {
  return render(
    <TopBar
      project="Meridian Home Supply"
      timeRemainingMinutes={30}
      workspaceMutable
      panelOpen
      onTogglePanel={() => {}}
      {...props}
    />,
  )
}

describe("TopBar session timer modes", () => {
  it("holds the full allocation static and never ticks when no server deadline", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-08-31T12:00:00Z"))
    renderTopBar({ timeRemainingMinutes: 30, timeboxDeadlineAt: null })

    expect(screen.getByText("30:00")).toBeInTheDocument()
    act(() => vi.advanceTimersByTime(5000))
    expect(screen.getByText("30:00")).toBeInTheDocument()
    expect(screen.queryByText("29:55")).toBeNull()
  })
})

describe("TopBar pause button (L743)", () => {
  const deadline = "2026-12-13T16:00:00Z"

  it("sits beside a running timer while the workspace can change", () => {
    const onPause = vi.fn()
    renderTopBar({ timeboxDeadlineAt: deadline, onPause })

    fireEvent.click(screen.getByRole("button", { name: "Pause timer" }))
    expect(onPause).toHaveBeenCalledTimes(1)
  })

  it.each([
    ["no deadline", { timeboxDeadlineAt: null }],
    ["a workspace that cannot change", { timeboxDeadlineAt: deadline, workspaceMutable: false }],
  ])("is absent with %s", (_case, props) => {
    renderTopBar({ onPause: vi.fn(), ...props })

    expect(screen.queryByRole("button", { name: "Pause timer" })).toBeNull()
  })

  it("is disabled while a pause may not start, and names a running pause", () => {
    const { rerender } = renderTopBar({ timeboxDeadlineAt: deadline, onPause: vi.fn(), pauseDisabled: true })
    expect(screen.getByRole("button", { name: "Pause timer" })).toBeDisabled()
    expect(screen.queryByText("Pausing…")).toBeNull()

    rerender(
      <TopBar project="Meridian Home Supply" timeRemainingMinutes={30} timeboxDeadlineAt={deadline} workspaceMutable panelOpen onTogglePanel={() => {}} onPause={vi.fn()} pauseDisabled pausing />,
    )
    expect(screen.getByText("Pausing…")).toBeInTheDocument()
  })
})

describe("TopBar breadcrumb", () => {
  it("omits the breadcrumb landmark when there is no project", () => {
    renderTopBar({ project: "" })

    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).toBeNull()
  })
})
