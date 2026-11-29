import type React from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, render, screen } from "@testing-library/react"

vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children, width, height }: {
    children: React.ReactNode
    width: number
    height: number
  }) => (
    <div data-testid="responsive-container" data-width={width} data-height={height}>
      {children}
    </div>
  ),
  Tooltip: () => null,
  Legend: () => null,
}))

import { ChartContainer } from "@/components/ui/chart"

afterEach(() => vi.unstubAllGlobals())

describe("ChartContainer", () => {
  it("waits for both dimensions, follows resizes, and disconnects on unmount", async () => {
    let measure: (width: number, height: number) => void = () => {}
    const disconnect = vi.fn()
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: ResizeObserverCallback) {
        measure = (width, height) => callback([
          { contentRect: { width, height } } as ResizeObserverEntry,
        ], this as unknown as ResizeObserver)
      }
      observe() {}
      disconnect = disconnect
    })
    const { container, unmount } = render(
      <ChartContainer aria-hidden="true" className="h-[240px] w-full" config={{}}>
        <div data-testid="chart-child" />
      </ChartContainer>,
    )
    expect(container.querySelector('[data-slot="chart-loading"]')).toBeInTheDocument()
    expect(screen.queryByTestId("responsive-container")).not.toBeInTheDocument()
    act(() => measure(640, 0))
    expect(screen.queryByTestId("responsive-container")).not.toBeInTheDocument()
    act(() => measure(0, 240))
    expect(screen.queryByTestId("responsive-container")).not.toBeInTheDocument()
    act(() => measure(640, 240))
    expect(await screen.findByTestId("responsive-container")).toHaveAttribute("data-width", "640")
    expect(screen.getByTestId("chart-child")).toBeInTheDocument()
    act(() => measure(480, 240))
    expect(screen.getByTestId("responsive-container")).toHaveAttribute("data-width", "480")
    expect(screen.getByTestId("responsive-container")).toHaveAttribute("data-height", "240")
    act(() => measure(0, 0))
    expect(screen.queryByTestId("responsive-container")).not.toBeInTheDocument()
    expect(container.querySelector('[data-slot="chart"]')).toHaveClass("h-[240px]")
    expect(container.querySelector('[data-slot="chart"]')).toHaveAttribute("aria-hidden", "true")
    unmount()
    expect(disconnect).toHaveBeenCalledOnce()
  })
})
