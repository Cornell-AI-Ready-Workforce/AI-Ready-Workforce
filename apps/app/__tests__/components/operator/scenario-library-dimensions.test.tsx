import { render, screen, within } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { ScenarioDetail, ScenarioLibrary, type ScenarioSummary } from "@/components/operator/scenario-library"

// The catalogue and the detail read each task's scored dimensions: all four
// skills or a subset, plus Adaptive Flexibility where Task 2 scores it.
const FOUR_D = ["delegation", "description", "discernment", "diligence"]

function summary(overrides: Partial<ScenarioSummary>): ScenarioSummary {
  return {
    id: "fam-1",
    scenarioId: "northwind-planning",
    name: "Northwind Planning",
    href: "/operator/scenarios/fam-1",
    taskMinutes: [30, 30],
    minutes: 60,
    status: "published",
    registered: true,
    availableTo: "All organizations",
    taskDimensions: [FOUR_D, [...FOUR_D, "adaptive_flexibility"]],
    noAfScore: false,
    ...overrides,
  }
}

function dimensionsCell(scenario: ScenarioSummary): string | null {
  render(<ScenarioLibrary scenarios={[{ ...scenario, organizationNames: [] }]} />)
  const row = screen.getByRole("link", { name: scenario.name }).closest("tr")!
  return within(row).getAllByRole("cell")[3].textContent
}

function detailRows(scenario: ScenarioSummary): string[][] {
  render(<ScenarioDetail scenario={scenario} libraryHref="/operator/scenarios" organizations={[]} actions={null} panel={null} />)
  const table = within(screen.getByRole("region", { name: "Measured dimensions" })).getByRole("table")
  return within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) =>
      within(row)
        .getAllByRole("cell")
        .map((cell) => (within(cell).queryByRole("img", { name: "Measured" }) ? "✓" : cell.textContent ?? "")),
    )
}

describe("scenario library dimensions", () => {
  it.each([
    ["four skills and a scored Adaptive Flexibility", summary({}), "4D · Adaptive"],
    ["four skills, Adaptive Flexibility label only", summary({ taskDimensions: [FOUR_D, FOUR_D], noAfScore: true }), "4D · Adaptive?"],
    ["one skill in one task", summary({ taskMinutes: [30], minutes: 30, taskDimensions: [["description"]] }), "Description"],
    ["one skill, Adaptive Flexibility label only", summary({ taskDimensions: [["description"], ["description"]], noAfScore: true }), "Description · Adaptive?"],
    ["no skills in a draft without a scoring unit", summary({ taskDimensions: [[], []] }), "—"],
    ["no skills and no Adaptive Flexibility score", summary({ taskDimensions: [[], []], noAfScore: true }), "—"],
    ["no skills in one task", summary({ taskMinutes: [30], minutes: 30, taskDimensions: [[]] }), "—"],
  ])("names %s", (_, scenario, text) => {
    expect(dimensionsCell(scenario)).toBe(text)
  })
})

describe("scenario detail measured dimensions", () => {
  it("marks each scored skill per task and Adaptive Flexibility in Task 2", () => {
    expect(detailRows(summary({}))).toEqual([
      ["Delegation", "✓", "✓"],
      ["Description", "✓", "✓"],
      ["Discernment", "✓", "✓"],
      ["Diligence", "✓", "✓"],
      ["Adaptive Flexibility", "—", "✓"],
    ])
  })

  it("lists only the scored skill and keeps Adaptive Flexibility label only", () => {
    expect(detailRows(summary({ taskDimensions: [["description"], ["description"]], noAfScore: true }))).toEqual([
      ["Description", "✓", "✓"],
      ["Adaptive Flexibility", "—", "—?"],
    ])
  })

  it.each([
    ["two tasks", summary({ taskDimensions: [[], []] })],
    ["two tasks, no Adaptive Flexibility score", summary({ taskDimensions: [[], []], noAfScore: true })],
    ["one task", summary({ taskMinutes: [30], minutes: 30, taskDimensions: [[]] })],
  ])("shows one dash row and no Adaptive Flexibility row with no scoring unit (%s)", (_, scenario) => {
    expect(detailRows(scenario)).toEqual([["—"]])
  })

  it("has one Task column and no Adaptive Flexibility row for a one-task scenario", () => {
    expect(detailRows(summary({ taskMinutes: [30], minutes: 30, taskDimensions: [FOUR_D] }))).toEqual([
      ["Delegation", "✓"],
      ["Description", "✓"],
      ["Discernment", "✓"],
      ["Diligence", "✓"],
    ])
  })
})
