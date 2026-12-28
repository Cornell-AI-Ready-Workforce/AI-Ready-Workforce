import { fireEvent, render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"

import { CompletedHero, DailyChart } from "@/components/portal/dashboard-overview"
import type { DashboardDay } from "@/components/portal/dashboard-types"

/** `count` days named "Day 1" onwards; days without a value have nobody. */
function days(count: number, values: Record<number, Pick<DashboardDay, "entered" | "completed">> = {}): DashboardDay[] {
  return Array.from({ length: count }, (_, index) => ({
    label: `Day ${index + 1}`,
    ...(values[index + 1] ?? { entered: 0, completed: 0 }),
  }))
}

const chart = () => screen.getByRole("img")

/** Moves the pointer over the middle of a day, on a plot 100 px wide per day. */
function pointAtDay(day: number, count: number) {
  const plot = chart().firstElementChild
  if (!(plot instanceof HTMLElement)) throw new Error("no plot")
  vi.spyOn(plot, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, count * 100, 300))
  fireEvent.pointerMove(plot, { clientX: (day - 0.5) * 100 })
  return plot
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe("DailyChart", () => {
  it("renders an empty range without a curve instead of crashing", () => {
    const { container } = render(<DailyChart days={[]} />)

    expect(screen.getByRole("img", { name: "No days in range" })).toBeInTheDocument()
    expect(container.querySelector("svg path")).toBeNull()
  })

  it("draws round gridlines from zero to above the highest day", () => {
    render(<DailyChart days={days(7, { 3: { entered: 20, completed: 16 } })} />)

    for (const value of ["0", "5", "10", "15", "20"]) expect(within(chart()).getByText(value)).toBeInTheDocument()
  })

  it.each([
    [7, [1, 2, 3, 4, 5, 6, 7]],
    [30, [1, 7, 13, 19, 25, 30]],
    [90, [1, 16, 31, 46, 61, 76, 90]],
  ])("labels evenly spaced days and the last day over %i days", (count, labelled) => {
    render(<DailyChart days={days(count)} />)

    expect(within(chart()).getAllByText(/^Day \d+$/).map((label) => label.textContent)).toEqual(
      labelled.map((day) => `Day ${day}`),
    )
  })

  it("marks the highest day of the selected series with its value", async () => {
    const user = userEvent.setup()
    render(<DailyChart days={days(7, { 3: { entered: 9, completed: 7 }, 4: { entered: 13, completed: 2 } })} />)

    expect(within(chart()).getByText("7")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "entered" }))

    expect(within(chart()).getByText("13")).toBeInTheDocument()
    expect(within(chart()).queryByText("7")).toBeNull()
  })

  it("drops the label before the last one on a narrow chart, except over a week", () => {
    const { rerender } = render(<DailyChart days={days(30)} />)

    expect(within(chart()).getByText("Day 25").parentElement).toHaveClass("@max-[500px]:invisible")
    expect(within(chart()).getByText("Day 30").parentElement).not.toHaveClass("@max-[500px]:invisible")

    rerender(<DailyChart days={days(7)} />)
    expect(within(chart()).getByText("Day 6").parentElement).not.toHaveClass("@max-[500px]:invisible")
  })

  it("keeps the value of a first-day peak off the axis numbers", () => {
    const { rerender } = render(<DailyChart days={days(90, { 1: { entered: 20, completed: 19 } })} />)
    expect(within(chart()).getByText("19")).toHaveAttribute("text-anchor", "start")

    rerender(<DailyChart days={days(90, { 40: { entered: 20, completed: 19 } })} />)
    expect(within(chart()).getByText("19")).toHaveAttribute("text-anchor", "middle")
  })

  it("marks no day when nobody is in the range", () => {
    const { container } = render(<DailyChart days={days(7)} />)

    expect(container.querySelector("circle")).toBeNull()
  })

  it("shows both counts of the day under the pointer until the pointer leaves", () => {
    render(<DailyChart days={days(30, { 2: { entered: 38, completed: 26 }, 9: { entered: 57, completed: 43 } })} />)

    const plot = pointAtDay(2, 30)
    expect(within(chart()).getByText("Day 2")).toBeInTheDocument()
    expect(within(chart()).getByText("38")).toBeInTheDocument()
    expect(within(chart()).getByText("26")).toBeInTheDocument()

    fireEvent.pointerLeave(plot)
    expect(within(chart()).queryByText("Day 2")).toBeNull()
  })

  it("gives both counts of each day to the keyboard and to screen readers", async () => {
    const user = userEvent.setup()
    render(<DailyChart days={days(30, { 29: { entered: 57, completed: 43 }, 30: { entered: 38, completed: 26 } })} />)

    await user.click(screen.getByRole("button", { name: "completed" }))
    await user.tab()
    const day = screen.getByRole("slider", { name: "Day" })
    expect(day).toHaveFocus()
    expect(day).toHaveAttribute("aria-valuetext", "Day 30: 38 entered, 26 completed")
    expect(within(chart()).getByText("38")).toBeInTheDocument()

    // jsdom does not move a range input on the arrow keys; the browser fires this change.
    fireEvent.change(day, { target: { value: "28" } })
    expect(day).toHaveAttribute("aria-valuetext", "Day 29: 57 entered, 43 completed")
    expect(within(chart()).getByText("57")).toBeInTheDocument()

    await user.tab()
    expect(within(chart()).queryByText("57")).toBeNull()
  })

  it("keeps the counts inside a narrow plot and opens them away from the day", () => {
    render(<DailyChart days={days(7, { 4: { entered: 38, completed: 26 }, 5: { entered: 57, completed: 43 } })} />)

    pointAtDay(4, 7)
    const middle = within(chart()).getByText("38").parentElement!.parentElement!
    expect(middle).toHaveClass("right-0", "@min-[500px]:left-full")
    // Below 500 px the plot, not the day, is what the counts are placed in.
    expect(middle.parentElement).toHaveClass("@min-[500px]:relative")
    expect(middle.parentElement).not.toHaveClass("relative")

    pointAtDay(5, 7)
    expect(within(chart()).getByText("57").parentElement!.parentElement).toHaveClass("left-0", "@min-[500px]:right-full")
  })

  it("drops the hovered day when a shorter range replaces it", () => {
    const { rerender } = render(<DailyChart days={days(30, { 29: { entered: 38, completed: 26 } })} />)
    pointAtDay(29, 30)
    expect(within(chart()).getByText("38")).toBeInTheDocument()

    rerender(<DailyChart days={days(7)} />)

    expect(within(chart()).queryByText("38")).toBeNull()
    expect(within(chart()).getAllByText(/^Day \d+$/)).toHaveLength(7)
  })
})

describe("CompletedHero", () => {
  it("names the days that the number covers", () => {
    render(<CompletedHero completed={211} batches={[]} from="Nov 25" to="Dec 24" />)

    expect(screen.getByText("Nov 25 to Dec 24")).toBeInTheDocument()
  })

  it("lists batches largest first with their share of completed", () => {
    render(
      <CompletedHero
        completed={40}
        batches={[
          { label: "small.csv", completed: 10, invited: 20 },
          { label: "large.csv", completed: 30, invited: 60 },
        ]}
        from="Nov 25"
        to="Dec 24"
      />,
    )

    expect(screen.getAllByText(/\.csv$/).map((label) => label.textContent)).toEqual(["large.csv", "small.csv"])
    expect(screen.getByText("75% of completed · 60 invited")).toBeInTheDocument()
    expect(screen.getByText("25% of completed · 20 invited")).toBeInTheDocument()
  })
})
