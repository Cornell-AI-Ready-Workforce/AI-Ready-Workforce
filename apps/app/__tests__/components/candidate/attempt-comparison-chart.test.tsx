/**
 * AttemptComparisonChart — WS16 R-1 data-ready dual-attempt comparison chart.
 * Built on the shared chart primitive (ChartContainer + token-backed Recharts,
 * mocked here as in the employer chart tests). Verifies the screen-reader data
 * table, that 0–1 inputs are routed through fiveScale (no decimals leak), the
 * empty guard, that no weight badge (OD2b) is rendered, and that the dimension
 * names tilt on phones only.
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

const chartRows = vi.hoisted(() => ({
  current: [] as Array<Record<string, string | number | null>>,
}))
const xAxisProps = vi.hoisted(() => ({ current: {} as Record<string, unknown> }))

// Layout is covered by chart-container.test; these tests exercise chart data.
vi.mock("@/components/ui/chart", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/components/ui/chart")>(),
  ChartContainer: ({ children, config: _config, ...props }: React.ComponentProps<"div"> & { config: unknown }) => {
    void _config
    return <div {...props}>{children}</div>
  },
}))

vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="responsive-container">{children}</div>
  ),
  BarChart: ({ children, data }: { children: React.ReactNode; data: typeof chartRows.current }) => {
    chartRows.current = data
    return (
      <div data-testid="bar-chart" data-row-count={data.length}>
        {children}
      </div>
    )
  },
  Bar: ({
    children,
    dataKey,
    fillOpacity,
  }: {
    children?: React.ReactNode
    dataKey: string
    fillOpacity?: number
  }) => {
    const presentRows = chartRows.current.filter((row) => row[dataKey] != null)
    return (
      <div data-testid="bar" data-series={dataKey} data-opacity={fillOpacity ?? 1}>
        {presentRows.map((row) => (
          <div key={String(row.key)} data-testid={`bar-segment-${dataKey}-${String(row.key)}`}>
            <span data-testid={`value-label-${dataKey}-${String(row.key)}`}>
              {String(row[dataKey])}
            </span>
          </div>
        ))}
        {children}
      </div>
    )
  },
  XAxis: (props: Record<string, unknown>) => {
    xAxisProps.current = props
    return null
  },
  YAxis: () => null,
  CartesianGrid: () => null,
  LabelList: () => null,
  Legend: () => null,
}))

import { AttemptComparisonChart } from "@/components/candidate/attempt-comparison-chart"
import type { AttemptComparisonDimension } from "@/components/candidate/attempt-comparison-chart"

// Normalized 0–1 inputs; fiveScale rounds each to a whole number out of 5.
const DIMENSIONS: AttemptComparisonDimension[] = [
  { key: "delegation", label: "Delegation", attempt1: 0.63, attempt2: 0.78 },
  { key: "discernment", label: "Discernment", attempt1: 0.42, attempt2: 0.61 },
  { key: "diligence", label: "Diligence", attempt1: 0.79, attempt2: 0.83 },
]

describe("AttemptComparisonChart", () => {
  it("exposes a screen-reader table of whole-number scores and routes inputs through fiveScale", () => {
    const { container } = render(<AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="ai_feedback" />)

    expect(screen.getByRole("heading", { name: "Change after feedback" })).toBeInTheDocument()

    const delegationRow = screen.getByRole("rowheader", { name: "Delegation" }).closest("tr")!
    expect(within(delegationRow).getByText("3 out of 5")).toBeInTheDocument()
    expect(within(delegationRow).getByText("4 out of 5")).toBeInTheDocument()
    const discernmentRow = screen.getByRole("rowheader", { name: "Discernment" }).closest("tr")!
    expect(within(discernmentRow).getByText("2 out of 5")).toBeInTheDocument()
    expect(within(discernmentRow).getByText("3 out of 5")).toBeInTheDocument()

    // Decimals never leak onto the surface, and no weight badge (OD2b).
    expect(container.textContent).not.toMatch(/0\.\d/)
    expect(container.textContent).not.toMatch(/2\s*×|×\s*2|weighted|weight/i)

  })

  it("names the movement by pilot arm — the control arm never saw feedback to change after", () => {
    const { rerender } = render(
      <AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="ai_feedback" />,
    )
    expect(screen.getByRole("heading", { name: "Change after feedback" })).toBeInTheDocument()

    rerender(<AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="ai_feedback_chat" />)
    expect(screen.getByRole("heading", { name: "Change after feedback" })).toBeInTheDocument()

    rerender(<AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="self_reflection" />)
    expect(screen.getByRole("heading", { name: "Change between tasks" })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: /after feedback/i })).toBeNull()
  })

  it("renders nothing when there are no dimensions", () => {
    const { container } = render(<AttemptComparisonChart dimensions={[]} feedbackCondition="ai_feedback" />)
    expect(container).toBeEmptyDOMElement()
  })

  it("renders the union of scored dimensions without a bar or value label for a missing score", async () => {
    render(
      <AttemptComparisonChart
        feedbackCondition="ai_feedback"
        dimensions={[
          { key: "delegation", label: "Delegation", attempt1: 0.6, attempt2: null },
          { key: "diligence", label: "Diligence", attempt1: 0.4, attempt2: 0.8 },
        ]}
      />,
    )

    expect(await screen.findByTestId("bar-segment-attempt1-delegation")).toBeInTheDocument()
    expect(screen.queryByTestId("bar-segment-attempt2-delegation")).toBeNull()
    expect(screen.getByTestId("bar-segment-attempt1-diligence")).toBeInTheDocument()
    expect(screen.getByTestId("bar-segment-attempt2-diligence")).toBeInTheDocument()
    expect(screen.queryByTestId("value-label-attempt2-delegation")).toBeNull()

    const delegationRow = screen.getByRole("rowheader", { name: "Delegation" }).closest("tr")!
    expect(within(delegationRow).getByText("3 out of 5")).toBeInTheDocument()
    expect(within(delegationRow).getByText("Not yet observed")).toBeInTheDocument()
  })

  it("highlights either attempt without hiding the comparison", async () => {
    const user = userEvent.setup()
    render(<AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="ai_feedback" />)

    const attempt1 = screen.getByRole("button", { name: "Task 1" })
    const attempt2 = screen.getByRole("button", { name: "Task 2" })
    const both = screen.getByRole("button", { name: "Both" })
    expect(both).toHaveAttribute("aria-pressed", "true")

    await user.click(attempt1)
    expect(attempt1).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByTestId("bar-chart").querySelector('[data-series="attempt1"]')).toHaveAttribute(
      "data-opacity",
      "1",
    )
    expect(screen.getByTestId("bar-chart").querySelector('[data-series="attempt2"]')).toHaveAttribute(
      "data-opacity",
      "0.18",
    )

    await user.click(attempt2)
    expect(attempt2).toHaveAttribute("aria-pressed", "true")
    expect(both).toHaveAttribute("aria-pressed", "false")
  })

  describe("dimension names", () => {
    const desktopMatchMedia = window.matchMedia
    afterEach(() => {
      window.matchMedia = desktopMatchMedia
    })

    it("stay level on desktop", async () => {
      render(<AttemptComparisonChart dimensions={DIMENSIONS} feedbackCondition="ai_feedback" />)
      await screen.findByTestId("bar-chart")
      expect(xAxisProps.current).not.toHaveProperty("angle")
      expect(xAxisProps.current).not.toHaveProperty("height")
      expect(screen.getByTestId("bar-chart").parentElement).not.toHaveAttribute("style")
    })

    it("tilt on phones, with the axis and the chart grown to the longest name", async () => {
      window.matchMedia = (query: string) => ({ ...desktopMatchMedia(query), matches: query === "(max-width: 767px)" })
      render(
        <AttemptComparisonChart
          feedbackCondition="ai_feedback"
          dimensions={[...DIMENSIONS, { key: "deliver", label: "Deliverable Quality", attempt1: 0.6, attempt2: 0.8 }]}
        />,
      )
      await screen.findByTestId("bar-chart")
      expect(xAxisProps.current).toMatchObject({ angle: -40, textAnchor: "end", interval: 0 })
      // "Deliverable Quality" is 19 characters: 19 × 7.2 px × sin 40° ≈ 88 px, plus 16 px.
      expect(xAxisProps.current.height).toBe(104)
      expect(screen.getByTestId("bar-chart").parentElement).toHaveStyle({ height: "314px" })
    })
  })
})
