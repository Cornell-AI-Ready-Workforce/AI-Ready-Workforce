import type {
  DashboardBandTask,
  DimensionScoreRow,
  Hideable,
  MedianTime,
  WeekBreakdownRow,
  WeekCell,
} from "@/components/portal/dashboard-types"
import type { EmployerDashboardProps } from "@/components/portal/employer-dashboard"
import type {
  OrgDashboardBandStatistic,
  OrgDashboardResponse,
  OrgDashboardTaskStatistic,
  OrgDashboardTime,
} from "@/lib/aiw/types"

// Maps the org dashboard DTO onto the dashboard components. The backend owns
// suppression: only a "visible" statistic carries a number.

// Smallest group the backend discloses: architecture/organization-portal.md
// requires five observations and five completions per statistic
// (apps/api/app/services/org_dashboard.py). Duplicated because the DTO does
// not carry the threshold and the stat strip shows "N of 5" while suppressed.
export const DASHBOARD_MIN_GROUP = 5

type Statistic = Pick<OrgDashboardTaskStatistic, "disclosure_status" | "mean">

const DIMENSION_LABELS = {
  delegation: "Delegation",
  description: "Description",
  discernment: "Discernment",
  diligence: "Diligence",
  deliver: "Deliverable Quality",
} as const

const DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" })
const MONTH = new Intl.DateTimeFormat("en-US", { month: "short", timeZone: "UTC" })

/** "2026-09-30" → "Sep 30". */
function dayLabel(date: string): string {
  return DAY.format(new Date(`${date}T00:00:00Z`))
}

/** "Sep 24–30", or "Aug 28–Sep 3" across months. */
function weekLabel(start: string, end: string): string {
  const first = new Date(`${start}T00:00:00Z`)
  const last = new Date(`${end}T00:00:00Z`)
  return MONTH.format(first) === MONTH.format(last)
    ? `${dayLabel(start)}–${last.getUTCDate()}`
    : `${dayLabel(start)}–${dayLabel(end)}`
}

function hideable(statistic: Statistic): Hideable {
  return statistic.disclosure_status === "visible" && statistic.mean != null ? statistic.mean : "hidden"
}

/** Week cells: no people or mixed scenarios is "—"; any other non-visible statistic is a lock. */
function weekCell(statistic: Statistic): WeekCell {
  return statistic.disclosure_status === "empty" || statistic.disclosure_status === "mixed_scenarios"
    ? null
    : hideable(statistic)
}

function bandTask(statistic: OrgDashboardBandStatistic): DashboardBandTask {
  return {
    eligible: statistic.eligible_count,
    counts: statistic.disclosure_status === "visible" ? (statistic.counts ?? null) : null,
  }
}

function medianTime(time: OrgDashboardTime): MedianTime {
  if (time.disclosure_status !== "visible" || time.median == null || time.p25 == null || time.p75 == null) {
    return "hidden"
  }
  return { minutes: Math.round(time.median), lowerQuartile: Math.round(time.p25), upperQuartile: Math.round(time.p75) }
}

function weekMedian(time: OrgDashboardTime): WeekCell {
  if (time.disclosure_status === "empty") return null
  const median = medianTime(time)
  return median === "hidden" ? "hidden" : median.minutes
}

export function dashboardFromDto(
  dto: OrgDashboardResponse,
  handlers: Pick<EmployerDashboardProps["header"], "onGroupChange" | "onRangeChange">,
): EmployerDashboardProps {
  const rows: DimensionScoreRow[] = dto.dimensions.flatMap((dimension) =>
    dimension.key === "adaptive_flexibility"
      ? []
      : [
          {
            name: DIMENSION_LABELS[dimension.key],
            task1: hideable(dimension.task_1),
            task2: hideable(dimension.task_2),
            change: hideable(dimension.change),
          },
        ],
  )
  const af = dto.dimensions.find((dimension) => dimension.key === "adaptive_flexibility")

  const weeks: WeekBreakdownRow[] = dto.weeks.map((week) => ({
    label: weekLabel(week.start_date, week.end_date),
    entered: week.entered,
    completed: week.completed,
    task1: weekCell(week.score.task_1),
    task2: weekCell(week.score.task_2),
    change: weekCell(week.score.change),
    medianMinutes: weekMedian(week.time),
  }))

  // Groups are "all" plus one "scn:<id>" per assigned scenario; the header adds "All employees" itself.
  const scenarios = dto.groups.filter((group) => group.id !== "all").map((group) => ({ id: group.id, name: group.label }))
  // The backend marks every score "mixed_scenarios" when the group spans scenarios.
  const scenarioNames = dto.score.task_1.disclosure_status === "mixed_scenarios" ? (dto.score.scenario_names ?? []) : null
  // A one-task scenario shows Task 1 only (L570); no task count or two tasks render as before.
  const oneTask = dto.scenario_task_count === 1
  const task1Scored = dto.score.task_1.eligible_count

  return {
    header: {
      scenarios,
      group: dto.group,
      range: dto.window.range_days,
      from: dayLabel(dto.window.start_date),
      to: dayLabel(dto.window.end_date),
      scenarioName: scenarios.length === 1 ? scenarios[0].name : null,
      ...handlers,
    },
    hero: {
      completed: dto.hero_completed,
      batches: dto.split.map((split) => ({ label: split.label, completed: split.completed, invited: split.invited })),
    },
    days: dto.daily.map((day) => ({ label: dayLabel(day.date), entered: day.entered, completed: day.completed })),
    stats: {
      invited: dto.totals.invited,
      batchCount: dto.totals.batch_count,
      enteredInRange: dto.totals.entered,
      enteredAllTime: dto.totals.entered_all_time,
      completedAllTime: dto.totals.completed_all_time,
      completedInRange: dto.hero_completed,
      medianTime: medianTime(dto.time),
      averageScore: scenarioNames
        ? { kind: "mixed", scenarioCount: scenarioNames.length }
        : oneTask
          ? { kind: "one_task", score: hideable(dto.score.task_1), scoredCount: task1Scored }
          : {
            kind: "single",
            task1: hideable(dto.score.task_1),
            task2: hideable(dto.score.task_2),
            change: hideable(dto.score.change),
            bothCount: dto.score.change.eligible_count,
          },
      minGroupSize: DASHBOARD_MIN_GROUP,
      retiredScoreExcluded: dto.retired_score_excluded_count,
    },
    breakdown: {
      byDimension: scenarioNames
        ? { kind: "mixed", scenarioNames }
        : oneTask
          ? { kind: "one_task", rows: rows.map((row) => ({ name: row.name, score: row.task1 })), peopleScored: task1Scored }
          : {
            kind: "single",
            rows,
            // Steps scoring has no Adaptive Flexibility number; the backend marks it unavailable.
            adaptiveFlexibility:
              !af || af.task_2.disclosure_status === "unavailable"
                ? { kind: "no_score" }
                : { kind: "score", task2: hideable(af.task_2) },
            peopleScored: {
              task1: task1Scored,
              task2: dto.score.task_2.eligible_count,
              both: dto.score.change.eligible_count,
            },
          },
      byWeek: weeks,
    },
    bands:
      dto.deliverable_quality_bands.task_1.disclosure_status === "mixed_scenarios"
        ? null
        : {
            task1: bandTask(dto.deliverable_quality_bands.task_1),
            task2: oneTask ? null : bandTask(dto.deliverable_quality_bands.task_2),
          },
    status: {
      notStarted: dto.status.not_started,
      inProgress: dto.status.in_progress,
      completed: dto.status.completed,
      linksIssued: dto.status.links_issued,
    },
  }
}

export function dashboardErrorMessage(status: number): string {
  // The BFF answers 503 when the API is unreachable.
  if (status === 503) return "Dashboard data is not available. Try again later, or contact the platform operator."
  return "The dashboard could not load. Try again."
}
