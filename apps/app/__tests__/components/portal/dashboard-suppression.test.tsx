import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it } from "vitest"

import { DashboardBreakdown } from "@/components/portal/dashboard-breakdown"
import type { DimensionBreakdown, WeekBreakdownRow } from "@/components/portal/dashboard-types"
import { ScoreChange } from "@/components/portal/portal-page"
import { StatStrip, type StatStripProps } from "@/components/portal/stat-strip"

const SCORE = /\d\.\d/

/** A suppressed value must not leak through text, a title or an aria-* attribute. */
function expectNoScore(element: HTMLElement) {
  expect(element.textContent).not.toMatch(SCORE)
  for (const node of [element, ...element.querySelectorAll("*")]) {
    for (const attribute of node.attributes) {
      if (attribute.name === "title" || attribute.name.startsWith("aria-")) {
        expect(attribute.value, `${attribute.name} on <${node.tagName.toLowerCase()}>`).not.toMatch(SCORE)
      }
    }
  }
}

const BASE_STATS: StatStripProps = {
  invited: 12,
  batchCount: 1,
  enteredInRange: 6,
  enteredAllTime: 7,
  completedAllTime: 3,
  completedInRange: 3,
  medianTime: "hidden",
  averageScore: { kind: "single", task1: "hidden", task2: "hidden", change: "hidden", bothCount: 3 },
  minGroupSize: 5,
  retiredScoreExcluded: 0,
}

function statCell(label: string): HTMLElement {
  const cell = screen.getByText(label).closest("div")?.parentElement
  if (!cell) throw new Error(`no stat ${label}`)
  return cell
}

describe("StatStrip suppression", () => {
  it("shows locks and the group count, never a score, when both tasks are under the minimum", () => {
    render(<StatStrip {...BASE_STATS} />)

    const score = statCell("Average score")
    expect(within(score).getAllByRole("img", { name: "Hidden" })).toHaveLength(2)
    expect(score).toHaveTextContent("Task 1 → Task 2 · 3 of 5 with both")
    expectNoScore(score)

    const median = statCell("Median time")
    expect(median).toHaveTextContent("Hidden")
    expect(median).toHaveTextContent("3 of 5 completed")
    expect(median).not.toHaveTextContent("min")
    expectNoScore(median)
  })

  it("shows Task 1 with a lock for Task 2 when only Task 1 clears the minimum", () => {
    render(
      <StatStrip
        {...BASE_STATS}
        averageScore={{ kind: "single", task1: 3.1, task2: "hidden", change: "hidden", bothCount: 4 }}
      />,
    )

    const score = statCell("Average score")
    expect(score).toHaveTextContent("3.1")
    expect(within(score).getAllByRole("img", { name: "Hidden" })).toHaveLength(1)
    expect(score).toHaveTextContent("4 of 5 with both")
  })

  it("drops the \"of 5\" count when the backend hides a group that clears the minimum", () => {
    render(
      <StatStrip
        {...BASE_STATS}
        completedInRange={9}
        averageScore={{ kind: "single", task1: 3.1, task2: 3.3, change: "hidden", bothCount: 8 }}
      />,
    )

    const median = statCell("Median time")
    expect(median).toHaveTextContent("Hidden")
    expect(median).toHaveTextContent("9 completed · a week under 5")
    expect(median).not.toHaveTextContent("of 5")
    const score = statCell("Average score")
    expect(score).toHaveTextContent("Task 1 → Task 2 · 8 with both")
    expect(score).not.toHaveTextContent("of 5")
  })

  it("asks for one scenario instead of averaging across scenarios", () => {
    render(<StatStrip {...BASE_STATS} averageScore={{ kind: "mixed", scenarioCount: 2 }} />)

    const score = statCell("Average score")
    expect(score).toHaveTextContent("Select a scenario")
    expect(score).toHaveTextContent("2 scenarios")
    expect(score.textContent).not.toMatch(SCORE)
    expect(
      within(score).getByRole("button", {
        name: "Open decision: Open: whether scores from different scenarios can be combined. Shown: scores need one scenario.",
      }),
    ).toBeInTheDocument()
  })

  it("leaves out the Average score cell when the scenario scores a subset of skills", () => {
    render(<StatStrip {...BASE_STATS} averageScore={null} />)

    expect(screen.queryByText("Average score")).not.toBeInTheDocument()
    for (const label of ["Invited", "Entered workspace", "Completion rate", "Median time"]) {
      expect(screen.getByText(label)).toBeInTheDocument()
    }
  })
})

describe("DashboardBreakdown with no scored skill", () => {
  it("keeps the table with only the Adaptive Flexibility and People scored rows", () => {
    const byDimension: DimensionBreakdown = {
      kind: "single",
      rows: [],
      adaptiveFlexibility: { kind: "no_score" },
      peopleScored: { task1: 7, task2: 3, both: 3 },
    }
    render(<DashboardBreakdown byDimension={byDimension} byWeek={WEEKS} skillSubset />)

    expect(screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[0].textContent)).toEqual([
      "Adaptive Flexibility?",
      "People scored?",
    ])
  })

  it("keeps only the People scored row for a one-task scenario", () => {
    render(<DashboardBreakdown byDimension={{ kind: "one_task", rows: [], peopleScored: 7 }} byWeek={WEEKS} skillSubset />)

    expect(screen.getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual(["People scored?7"])
  })
})

const HIDDEN_T2: DimensionBreakdown = {
  kind: "single",
  rows: ["Delegation", "Description", "Discernment", "Diligence"].map((name) => ({
    name,
    task1: 3.0,
    task2: "hidden" as const,
    change: "hidden" as const,
  })),
  adaptiveFlexibility: { kind: "score", task2: "hidden" },
  peopleScored: { task1: 7, task2: 3, both: 3 },
}

const WEEKS: WeekBreakdownRow[] = [
  { label: "Sep 24–30", entered: 4, completed: 3, task1: 3.1, task2: "hidden", change: "hidden", medianMinutes: "hidden" },
  { label: "Sep 17–23", entered: 0, completed: 0, task1: null, task2: null, change: null, medianMinutes: null },
]

describe("DashboardBreakdown suppression", () => {
  it("renders hidden Task 2 and change cells as locks, keeping Task 1 scores and people counts", () => {
    render(<DashboardBreakdown byDimension={HIDDEN_T2} byWeek={WEEKS} skillSubset={false} />)

    const row = screen.getByRole("row", { name: /^Delegation/ })
    const cells = within(row).getAllByRole("cell")
    expect(cells[1]).toHaveTextContent("3.0")
    expect(cells[2]).toHaveTextContent("Hidden")
    expect(cells[3]).toHaveTextContent("Hidden")
    expectNoScore(cells[2])
    expectNoScore(cells[3])

    const af = within(screen.getByRole("row", { name: /^Adaptive Flexibility/ })).getAllByRole("cell")
    expect(af[2]).toHaveTextContent("Hidden")
    expectNoScore(af[2])

    const people = within(screen.getByRole("row", { name: /^People scored/ })).getAllByRole("cell")
    expect(people.map((cell) => cell.textContent)).toEqual(["People scored?", "7", "3", "3"])
  })

  it("shows the no-score Adaptive Flexibility row as dashes with its marker, never a score", () => {
    render(
      <DashboardBreakdown
        byDimension={{ ...HIDDEN_T2, adaptiveFlexibility: { kind: "no_score" } }}
        byWeek={WEEKS}
        skillSubset={false}
      />,
    )

    const row = screen.getByRole("row", { name: /^Adaptive Flexibility/ })
    expect(within(row).getAllByRole("cell").slice(1).map((cell) => cell.textContent)).toEqual(["—", "—", "—"])
    expect(
      within(row).getByRole("button", {
        name: "Open decision: Open: the AI Fluency Scorer gives no Adaptive Flexibility score. It gives the change since Task 1.",
      }),
    ).toBeInTheDocument()
  })

  it("replaces the dimension table with the Select a scenario panel when scenarios are mixed", () => {
    render(
      <DashboardBreakdown
        byDimension={{ kind: "mixed", scenarioNames: ["Recovery Day v3", "Recovery Day"] }}
        byWeek={WEEKS}
        skillSubset={false}
      />,
    )

    expect(screen.queryByRole("table")).toBeNull()
    const panel = screen.getByRole("status")
    expect(panel).toHaveTextContent("Select a scenario")
    expect(panel).toHaveTextContent("Recovery Day v3 · Recovery Day")
  })

  it("separates empty weeks (—) from suppressed weeks (lock) in the week view", async () => {
    const user = userEvent.setup()
    render(<DashboardBreakdown byDimension={HIDDEN_T2} byWeek={WEEKS} skillSubset={false} />)

    await user.click(screen.getByRole("button", { name: "week" }))

    const busy = within(screen.getByRole("row", { name: /^Sep 24–30/ })).getAllByRole("cell")
    expect(busy.map((cell) => cell.textContent)).toEqual(["Sep 24–30", "4", "3", "3.1", "Hidden", "Hidden", "Hidden"])
    busy.slice(4).forEach(expectNoScore)
    const empty = within(screen.getByRole("row", { name: /^Sep 17–23/ })).getAllByRole("cell")
    expect(empty.slice(3).map((cell) => cell.textContent)).toEqual(["—", "—", "—", "—"])
  })

  it("keeps week scores out when scenarios are mixed after switching from dimension to week", async () => {
    const user = userEvent.setup()
    const scored: WeekBreakdownRow[] = [
      { label: "Sep 24–30", entered: 9, completed: 8, task1: 3.1, task2: 3.5, change: 0.4, medianMinutes: 41 },
    ]
    render(
      <DashboardBreakdown byDimension={{ kind: "mixed", scenarioNames: ["Recovery Day v3", "Recovery Day"] }} byWeek={scored} skillSubset={false} />,
    )
    expect(screen.getByRole("status")).toHaveTextContent("Select a scenario")

    await user.click(screen.getByRole("button", { name: "week" }))

    const cells = within(screen.getByRole("row", { name: /^Sep 24–30/ })).getAllByRole("cell")
    expect(cells.map((cell) => cell.textContent)).toEqual(["Sep 24–30", "9", "8", "—", "—", "—", "41 min"])
  })
})

// L570, L576 (mock-up Dashboard B): a one-task scenario shows Task 1 only, as "Score".
describe("one-task scenario", () => {
  it("shows the average only with the people scored line", () => {
    render(<StatStrip {...BASE_STATS} averageScore={{ kind: "one_task", score: 3.1, scoredCount: 7 }} />)

    const score = statCell("Average score")
    expect(score).toHaveTextContent("3.1")
    expect(score).toHaveTextContent("7 people scored")
    expect(score).not.toHaveTextContent(/Task 2|→|with both/)
  })

  it("says person for one scored person", () => {
    render(<StatStrip {...BASE_STATS} averageScore={{ kind: "one_task", score: 3.1, scoredCount: 1 }} />)

    expect(statCell("Average score")).toHaveTextContent("1 person scored")
  })

  it("locks a hidden average and keeps the people scored line", () => {
    render(<StatStrip {...BASE_STATS} averageScore={{ kind: "one_task", score: "hidden", scoredCount: 3 }} />)

    const score = statCell("Average score")
    expect(within(score).getAllByRole("img", { name: "Hidden" })).toHaveLength(1)
    expect(score).toHaveTextContent("3 people scored")
    expectNoScore(score)
  })

  it("drops Task 2, Change and Adaptive Flexibility from both breakdown views", async () => {
    const user = userEvent.setup()
    const byDimension: DimensionBreakdown = {
      kind: "one_task",
      rows: [{ name: "Delegation", score: 3.0 }, { name: "Description", score: "hidden" }],
      peopleScored: 7,
    }
    render(<DashboardBreakdown byDimension={byDimension} byWeek={WEEKS} skillSubset={false} />)

    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Dimension", "Score"])
    expect(within(screen.getByRole("row", { name: /^Delegation/ })).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["Delegation", "3.0"])
    expect(screen.getByRole("row", { name: /^Description/ })).toHaveTextContent("Hidden")
    expect(screen.queryByRole("row", { name: /^Adaptive Flexibility/ })).toBeNull()
    const people = within(screen.getByRole("row", { name: /^People scored/ })).getAllByRole("cell")
    expect(people.map((cell) => cell.textContent)).toEqual(["People scored?", "7"])

    await user.click(screen.getByRole("button", { name: "week" }))
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Week", "Entered", "Completed", "Score", "Median time"])
    const busy = within(screen.getByRole("row", { name: /^Sep 24–30/ })).getAllByRole("cell")
    expect(busy.map((cell) => cell.textContent)).toEqual(["Sep 24–30", "4", "3", "3.1", "Hidden"])
  })
})

// A skill subset has no overall score: the week view keeps entry, completion and time only.
describe("skill subset week view", () => {
  const subsetRows = ["Delegation", "Description", "Discernment"].map((name) => ({
    name,
    task1: 3.0,
    task2: 3.2,
    change: 0.2,
  }))

  it.each([0, 1, 2, 3])("drops Task 1, Task 2 and Change for %i scored skills", async (count) => {
    const user = userEvent.setup()
    render(<DashboardBreakdown byDimension={{ ...HIDDEN_T2, rows: subsetRows.slice(0, count) }} byWeek={WEEKS} skillSubset />)

    await user.click(screen.getByRole("button", { name: "week" }))
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Week", "Entered", "Completed", "Median time"])
    expect(within(screen.getByRole("row", { name: /^Sep 24–30/ })).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Sep 24–30",
      "4",
      "3",
      "Hidden",
    ])
    expect(within(screen.getByRole("row", { name: /^Sep 17–23/ })).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Sep 17–23",
      "0",
      "0",
      "—",
    ])
  })

  it("drops the Score column for a one-task subset", async () => {
    const user = userEvent.setup()
    render(
      <DashboardBreakdown
        byDimension={{ kind: "one_task", rows: [{ name: "Description", score: 3.0 }], peopleScored: 7 }}
        byWeek={WEEKS}
        skillSubset
      />,
    )

    await user.click(screen.getByRole("button", { name: "week" }))
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Week", "Entered", "Completed", "Median time"])
  })

  it("keeps every score column as locks for an unscored full unit", async () => {
    const user = userEvent.setup()
    const unscored: WeekBreakdownRow[] = [
      { label: "Sep 24–30", entered: 4, completed: 3, task1: "hidden", task2: "hidden", change: "hidden", medianMinutes: "hidden" },
    ]
    const byDimension: DimensionBreakdown = {
      ...HIDDEN_T2,
      rows: HIDDEN_T2.rows.map((row) => ({ ...row, task1: "hidden" as const })),
      peopleScored: { task1: 0, task2: 0, both: 0 },
    }
    render(<DashboardBreakdown byDimension={byDimension} byWeek={unscored} skillSubset={false} />)

    expect(screen.getAllByRole("row", { name: /^(Delegation|Description|Discernment|Diligence)/ })).toHaveLength(4)
    await user.click(screen.getByRole("button", { name: "week" }))
    const cells = within(screen.getByRole("row", { name: /^Sep 24–30/ })).getAllByRole("cell")
    expect(cells.map((cell) => cell.textContent)).toEqual(["Sep 24–30", "4", "3", "Hidden", "Hidden", "Hidden", "Hidden"])
    cells.slice(3).forEach(expectNoScore)
  })
})

describe("ScoreChange rounding", () => {
  it.each([
    [0.36, "+0.4"],
    [-0.3, "−0.3"],
    [-0.04, "0.0"],
    [0.04, "0.0"],
  ])("%s renders %s", (value, text) => {
    const { container } = render(<ScoreChange value={value} />)
    expect(container.textContent).toBe(text)
  })
})

// L541: a session whose score is retired stays in the counts and is left out of every score;
// the notice sits with the score, not with the participation numbers.
describe("StatStrip retired scores", () => {
  it.each([
    [0, null],
    [1, "Old score hidden: 1 session."],
    [2, "Old score hidden: 2 sessions."],
  ])("names %i excluded sessions in the Average score cell", (count, notice) => {
    render(<StatStrip {...BASE_STATS} retiredScoreExcluded={count} />)

    if (notice === null) expect(screen.queryByText(/old score hidden/i)).not.toBeInTheDocument()
    else expect(within(statCell("Average score")).getByText(notice)).toBeInTheDocument()
  })

  it.each([
    [0, null],
    [1, "Old score hidden: 1 session."],
    [2, "Old score hidden: 2 sessions."],
  ])("keeps the notice for %i excluded sessions on the strip without an Average score cell", (count, notice) => {
    const { container } = render(<StatStrip {...BASE_STATS} averageScore={null} retiredScoreExcluded={count} />)

    if (notice === null) {
      expect(screen.queryByText(/old score hidden/i)).not.toBeInTheDocument()
      return
    }
    const strip = container.firstElementChild
    if (!(strip instanceof HTMLElement)) throw new Error("no stat strip")
    expect(within(strip).getByText(notice)).toBeInTheDocument()
    expect(screen.queryByText("Average score")).not.toBeInTheDocument()
  })
})
