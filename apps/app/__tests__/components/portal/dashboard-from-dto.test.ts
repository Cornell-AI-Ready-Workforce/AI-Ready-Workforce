import { describe, expect, it, vi } from "vitest"

import { dashboardFromDto } from "@/components/portal/dashboard-from-dto"
import type { OrgDashboardResponse, OrgDashboardTaskStatistic } from "@/lib/aiw/types"

function stat(disclosure_status: OrgDashboardTaskStatistic["disclosure_status"], mean: number | null, eligible_count = 12) {
  return { disclosure_status, mean, eligible_count }
}

const visible = (mean: number, count = 12) => stat("visible", mean, count)
const suppressed = (count = 3) => stat("suppressed", null, count)

const AF = {
  key: "adaptive_flexibility" as const,
  task_1: stat("unavailable", null, 0),
  task_2: stat("unavailable", null, 0),
  change: stat("unavailable", null, 0),
}

function dto(overrides: Partial<OrgDashboardResponse> = {}): OrgDashboardResponse {
  return {
    window: { range_days: 30, start_date: "2026-09-01", end_date: "2026-09-30", as_of: "2026-09-30T14:00:00Z", timezone: "UTC" },
    group: "all",
    groups: [
      { id: "all", label: "All employees" },
      { id: "scn:7c1d2e3f-0000-4000-8000-000000000001", label: "Recovery Day v3" },
    ],
    hero_completed: 145,
    split: [{ id: "4e1b0e9c-0b9a-4f5e-9a57-8f6f7c3b2a10", label: "acme-dallas-hub-sep.csv", completed: 145, invited: 248, share: 1 }],
    daily: [
      { date: "2026-09-01", entered: 0, completed: 0 },
      { date: "2026-09-02", entered: 4, completed: 2 },
    ],
    totals: { invited: 248, batch_count: 2, entered: 190, entered_all_time: 205, completed_all_time: 145, completion_rate: 0.58, entry_rate: 0.83 },
    time: { disclosure_status: "visible", eligible_count: 145, median: 41.4, mean: 43, p25: 33.2, p75: 55.6 },
    score: { task_1: visible(2.8, 150), task_2: visible(3.1, 145), change: visible(0.3, 140) },
    dimensions: [
      { key: "delegation", task_1: visible(2.9), task_2: visible(3.2), change: visible(0.3) },
      { key: "description", task_1: visible(2.7), task_2: suppressed(), change: suppressed() },
      { key: "discernment", task_1: visible(2.6), task_2: visible(3.0), change: visible(0.4) },
      { key: "diligence", task_1: visible(3.0), task_2: visible(3.1), change: visible(0.1) },
      AF,
    ],
    people_scored: { task_1: 150, task_2: 145, both: 140 },
    weeks: [
      {
        start_date: "2026-09-24", end_date: "2026-09-30", entered: 30, completed: 25,
        score: { task_1: visible(2.9), task_2: visible(3.3), change: suppressed(4) },
        time: { disclosure_status: "visible", eligible_count: 25, median: 39.6, mean: 40, p25: 30, p75: 50 },
      },
      {
        start_date: "2026-08-28", end_date: "2026-09-03", entered: 3, completed: 2,
        score: { task_1: suppressed(2), task_2: suppressed(2), change: suppressed(2) },
        time: { disclosure_status: "suppressed", eligible_count: 2 },
      },
      {
        start_date: "2026-08-21", end_date: "2026-08-27", entered: 0, completed: 0,
        score: { task_1: stat("empty", null, 0), task_2: stat("empty", null, 0), change: stat("empty", null, 0) },
        time: { disclosure_status: "empty", eligible_count: 0 },
      },
    ],
    status: { not_started: 43, in_progress: 60, completed: 145, links_issued: 248 },
    retired_score_excluded_count: 0,
    ...overrides,
  }
}

const handlers = { onGroupChange: vi.fn(), onRangeChange: vi.fn() }

describe("dashboardFromDto", () => {
  it("maps Task 1, Task 2 and change, and locks every non-visible statistic", () => {
    const props = dashboardFromDto(dto(), handlers)

    expect(props.stats.averageScore).toEqual({ kind: "single", task1: 2.8, task2: 3.1, change: 0.3, bothCount: 140 })
    const breakdown = props.breakdown.byDimension
    if (breakdown.kind !== "single") throw new Error("expected a single-scenario breakdown")
    expect(breakdown.rows.map((row) => row.name)).toEqual([
      "Delegation",
      "Description",
      "Discernment",
      "Diligence",
    ])
    expect(breakdown.rows[1]).toEqual({ name: "Description", task1: 2.7, task2: "hidden", change: "hidden" })
    expect(breakdown.adaptiveFlexibility).toEqual({ kind: "no_score" })
    expect(breakdown.peopleScored).toEqual({ task1: 150, task2: 145, both: 140 })
  })

  it("takes every people count from people_scored, not from the overall score", () => {
    const props = dashboardFromDto(dto({ people_scored: { task_1: 31, task_2: 29, both: 27 } }), handlers)

    expect(props.stats.averageScore).toMatchObject({ kind: "single", bothCount: 27 })
    expect(props.breakdown.byDimension).toMatchObject({ kind: "single", peopleScored: { task1: 31, task2: 29, both: 27 } })
    const oneTask = dashboardFromDto(dto({ scenario_task_count: 1, people_scored: { task_1: 31, task_2: 0, both: 0 } }), handlers)
    expect(oneTask.stats.averageScore).toMatchObject({ kind: "one_task", scoredCount: 31 })
    expect(oneTask.breakdown.byDimension).toMatchObject({ kind: "one_task", peopleScored: 31 })
  })

  it("shows only the one scored skill and no overall score", () => {
    const description = { key: "description" as const, task_1: visible(2.7), task_2: suppressed(), change: suppressed() }
    const props = dashboardFromDto(dto({ dimensions: [description, AF] }), handlers)

    expect(props.stats.averageScore).toBeNull()
    expect(props.breakdown.byDimension).toEqual({
      kind: "single",
      rows: [{ name: "Description", task1: 2.7, task2: "hidden", change: "hidden" }],
      adaptiveFlexibility: { kind: "no_score" },
      peopleScored: { task1: 150, task2: 145, both: 140 },
    })

    const oneTask = dashboardFromDto(dto({ scenario_task_count: 1, dimensions: [description] }), handlers)
    expect(oneTask.stats.averageScore).toBeNull()
    expect(oneTask.breakdown.byDimension).toEqual({ kind: "one_task", rows: [{ name: "Description", score: 2.7 }], peopleScored: 150 })
  })

  it.each([2, 3])("treats %i scored skills as a subset with no overall score", (count) => {
    const dimensions = [...dto().dimensions.slice(0, count), AF]
    const props = dashboardFromDto(dto({ dimensions }), handlers)

    expect(props.stats.averageScore).toBeNull()
    const breakdown = props.breakdown.byDimension
    if (breakdown.kind !== "single") throw new Error("expected a single-scenario breakdown")
    expect(breakdown.rows.map((row) => row.name)).toEqual(["Delegation", "Description", "Discernment"].slice(0, count))

    const oneTask = dashboardFromDto(dto({ scenario_task_count: 1, dimensions: dto().dimensions.slice(0, count) }), handlers)
    expect(oneTask.stats.averageScore).toBeNull()
    expect(oneTask.breakdown.byDimension).toMatchObject({ kind: "one_task" })
  })

  it("gives no overall score and no skill rows when no skill is scored", () => {
    const props = dashboardFromDto(dto({ dimensions: [AF], retired_score_excluded_count: 2 }), handlers)

    expect(props.stats.averageScore).toBeNull()
    expect(props.stats.retiredScoreExcluded).toBe(2)
    expect(props.breakdown.byDimension).toEqual({
      kind: "single",
      rows: [],
      adaptiveFlexibility: { kind: "no_score" },
      peopleScored: { task1: 150, task2: 145, both: 140 },
    })

    const oneTask = dashboardFromDto(dto({ scenario_task_count: 1, dimensions: [] }), handlers)
    expect(oneTask.stats.averageScore).toBeNull()
    expect(oneTask.breakdown.byDimension).toEqual({ kind: "one_task", rows: [], peopleScored: 150 })
  })

  it.each([0, 1, 2, 3])("marks %i configured skills as a subset for the week view", (count) => {
    const dimensions = [...dto().dimensions.slice(0, count), AF]
    expect(dashboardFromDto(dto({ dimensions }), handlers).breakdown.skillSubset).toBe(true)
    expect(dashboardFromDto(dto({ scenario_task_count: 1, dimensions: dimensions.slice(0, count) }), handlers).breakdown.skillSubset).toBe(true)
  })

  it("keeps an unscored full unit as four locked rows with the overall score", () => {
    const empty = stat("empty", null, 0)
    const none = { task_1: empty, task_2: empty, change: empty }
    const props = dashboardFromDto(
      dto({
        score: none,
        dimensions: [...dto().dimensions.slice(0, 4).map((dimension) => ({ ...dimension, ...none })), AF],
        people_scored: { task_1: 0, task_2: 0, both: 0 },
      }),
      handlers,
    )

    expect(props.breakdown.skillSubset).toBe(false)
    expect(props.stats.averageScore).toEqual({ kind: "single", task1: "hidden", task2: "hidden", change: "hidden", bothCount: 0 })
    const breakdown = props.breakdown.byDimension
    if (breakdown.kind !== "single") throw new Error("expected a single-scenario breakdown")
    expect(breakdown.rows).toHaveLength(4)
    expect(breakdown.rows.every((row) => row.task1 === "hidden" && row.task2 === "hidden" && row.change === "hidden")).toBe(true)
  })

  it("never passes a number through for a suppressed overall score, even if the DTO carries one", () => {
    const props = dashboardFromDto(
      dto({
        score: { task_1: visible(2.8), task_2: stat("suppressed", 3.4, 4), change: stat("suppressed", 0.6, 4) },
        people_scored: { task_1: 12, task_2: 4, both: 4 },
      }),
      handlers,
    )

    expect(props.stats.averageScore).toMatchObject({ task1: 2.8, task2: "hidden", change: "hidden", bothCount: 4 })
  })

  it("carries the count of sessions with a retired score to the stat strip (L541)", () => {
    expect(dashboardFromDto(dto(), handlers).stats.retiredScoreExcluded).toBe(0)
    expect(dashboardFromDto(dto({ retired_score_excluded_count: 2 }), handlers).stats.retiredScoreExcluded).toBe(2)
  })

  it("hides median time unless it is visible, and rounds visible minutes", () => {
    expect(dashboardFromDto(dto(), handlers).stats.medianTime).toEqual({ minutes: 41, lowerQuartile: 33, upperQuartile: 56 })
    expect(
      dashboardFromDto(dto({ time: { disclosure_status: "suppressed", eligible_count: 3 } }), handlers).stats.medianTime,
    ).toBe("hidden")
  })

  it("labels weeks and separates empty weeks (—) from suppressed weeks (lock)", () => {
    const weeks = dashboardFromDto(dto(), handlers).breakdown.byWeek

    expect(weeks.map((week) => week.label)).toEqual(["Sep 24–30", "Aug 28–Sep 3", "Aug 21–27"])
    expect(weeks[0]).toMatchObject({ task1: 2.9, task2: 3.3, medianMinutes: 40 })
    expect(weeks[1]).toMatchObject({ task1: "hidden", task2: "hidden", change: "hidden", medianMinutes: "hidden" })
    expect(weeks[2]).toMatchObject({ task1: null, task2: null, change: null, medianMinutes: null })
  })

  it("hides a week's change on its own disclosure, even when both task scores show", () => {
    const weeks = dashboardFromDto(dto(), handlers).breakdown.byWeek
    expect(weeks[0]).toMatchObject({ task1: 2.9, task2: 3.3, change: "hidden" })

    const [week] = dto().weeks
    const visibleChange = dashboardFromDto(dto({ weeks: [{ ...week, score: { ...week.score, change: visible(0.4, 6) } }] }), handlers)
    expect(visibleChange.breakdown.byWeek[0].change).toBe(0.4)
  })

  it("locks a week the backend hides to protect other weeks, whatever its count", () => {
    const [week] = dto().weeks
    const hidden = { ...week, completed: 9, score: { task_1: suppressed(9), task_2: suppressed(9), change: suppressed(9) }, time: { disclosure_status: "suppressed" as const, eligible_count: 9 } }
    expect(dashboardFromDto(dto({ weeks: [hidden] }), handlers).breakdown.byWeek[0]).toMatchObject({
      completed: 9,
      task1: "hidden",
      task2: "hidden",
      change: "hidden",
      medianMinutes: "hidden",
    })
  })

  it("asks for one scenario when the group mixes scenarios", () => {
    const mixed = { disclosure_status: "mixed_scenarios" as const, mean: null, eligible_count: 20 }
    const names = ["Recovery Day v3", "Recovery Day"]
    const mixedScore = { task_1: mixed, task_2: mixed, change: mixed, scenario_names: names }
    const [week] = dto().weeks
    const props = dashboardFromDto(
      dto({
        score: mixedScore,
        dimensions: dto().dimensions.map((dimension) => ({ ...dimension, ...mixedScore })),
        weeks: [{ ...week, score: mixedScore }],
      }),
      handlers,
    )

    expect(props.stats.averageScore).toEqual({ kind: "mixed", scenarioCount: 2 })
    expect(props.breakdown.byDimension).toEqual({ kind: "mixed", scenarioNames: names })
    expect(props.breakdown.byWeek[0]).toMatchObject({ task1: null, task2: null, change: null })
    expect(props.breakdown.skillSubset).toBe(false)
  })

  // L570, L576: a one-task scenario shows Task 1 only; no task count or two tasks render as before.
  it("maps a one-task scenario to the Task 1 score and rows only", () => {
    const props = dashboardFromDto(dto({ scenario_task_count: 1 }), handlers)

    expect(props.stats.averageScore).toEqual({ kind: "one_task", score: 2.8, scoredCount: 150 })
    expect(props.breakdown.byDimension).toEqual({
      kind: "one_task",
      rows: [
        { name: "Delegation", score: 2.9 },
        { name: "Description", score: 2.7 },
        { name: "Discernment", score: 2.6 },
        { name: "Diligence", score: 3.0 },
      ],
      peopleScored: 150,
    })
    expect(dashboardFromDto(dto({ scenario_task_count: 2 }), handlers)).toEqual(dashboardFromDto(dto(), handlers))
    expect(dashboardFromDto(dto({ scenario_task_count: null }), handlers)).toEqual(dashboardFromDto(dto(), handlers))
  })

  it("offers each scenario group once and names no scenario when there are several", () => {
    const props = dashboardFromDto(
      dto({
        group: "scn:b",
        groups: [
          { id: "all", label: "All employees" },
          { id: "scn:a", label: "Recovery Day v3" },
          { id: "scn:b", label: "Recovery Day" },
        ],
      }),
      handlers,
    )

    expect(props.header).toMatchObject({
      group: "scn:b",
      scenarioName: null,
      scenarios: [
        { id: "scn:a", name: "Recovery Day v3" },
        { id: "scn:b", name: "Recovery Day" },
      ],
    })
  })

  it("maps the window, groups, split and daily series", () => {
    const props = dashboardFromDto(dto(), handlers)

    expect(props.header).toMatchObject({
      from: "Sep 1",
      to: "Sep 30",
      range: 30,
      group: "all",
      scenarioName: "Recovery Day v3",
      scenarios: [{ id: "scn:7c1d2e3f-0000-4000-8000-000000000001", name: "Recovery Day v3" }],
    })
    expect(props.hero.batches).toEqual([{ label: "acme-dallas-hub-sep.csv", completed: 145, invited: 248 }])
    expect(props.days).toEqual([
      { label: "Sep 1", entered: 0, completed: 0 },
      { label: "Sep 2", entered: 4, completed: 2 },
    ])
    expect(props.status).toEqual({ notStarted: 43, inProgress: 60, completed: 145, linksIssued: 248 })
  })
})
