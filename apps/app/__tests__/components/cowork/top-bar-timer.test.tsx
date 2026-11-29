import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, render, screen } from "@testing-library/react"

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

describe("TopBar breadcrumb", () => {
  it("omits the breadcrumb landmark when there is no project", () => {
    renderTopBar({ project: "" })

    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).toBeNull()
  })
})
