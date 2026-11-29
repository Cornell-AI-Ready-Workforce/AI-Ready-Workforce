// Prop shapes for the employer dashboard (WS23 round-3 mock, Flow 3). The
// backend decides suppression: a value below the group minimum arrives as
// "hidden" and renders as a lock, never a number.

import type { DeliverableQualityBandCounts } from "@/lib/aiw/types"

export type Hideable = number | "hidden"
/** Week-table cell: null when the week has no people ("—"). */
export type WeekCell = number | "hidden" | null

export type DashboardRange = 7 | 30 | 90
/** "all" or "scn:<scenario id>". */
export type DashboardGroup = string

export interface DashboardScenarioOption {
  id: string
  name: string
}

export interface DashboardBatchSplit {
  /** Upload file name. */
  label: string
  completed: number
  invited: number
}

export interface DashboardDay {
  /** Axis label, e.g. "Sep 30". */
  label: string
  entered: number
  completed: number
}

export type MedianTime = { minutes: number; lowerQuartile: number; upperQuartile: number } | "hidden"

// "one_task": a one-task scenario shows Task 1 only (L570).
export type AverageScore =
  | { kind: "mixed"; scenarioCount: number }
  | { kind: "single"; task1: Hideable; task2: Hideable; change: Hideable; bothCount: number }
  | { kind: "one_task"; score: Hideable; scoredCount: number }

export interface DimensionScoreRow {
  name: string
  task1: Hideable
  task2: Hideable
  change: Hideable
}

export type AdaptiveFlexibilityRow =
  /** Steps scoring gives no score: every cell shows "—". */
  | { kind: "no_score" }
  | { kind: "score"; task2: Hideable }

export type DimensionBreakdown =
  | { kind: "mixed"; scenarioNames: string[] }
  | {
      kind: "single"
      rows: DimensionScoreRow[]
      adaptiveFlexibility: AdaptiveFlexibilityRow
      peopleScored: { task1: number; task2: number; both: number }
    }
  | { kind: "one_task"; rows: Array<{ name: string; score: Hideable }>; peopleScored: number }

export interface WeekBreakdownRow {
  /** e.g. "Sep 24–30". */
  label: string
  entered: number
  completed: number
  task1: WeekCell
  task2: WeekCell
  change: WeekCell
  medianMinutes: WeekCell
}

/** One task's Deliverable Quality band counts; counts are null below the group minimum. */
export interface DashboardBandTask {
  eligible: number
  counts: DeliverableQualityBandCounts | null
}

/** Null when the group mixes scenarios; `task2` is null for a one-task scenario. */
export type DashboardBands = { task1: DashboardBandTask; task2: DashboardBandTask | null } | null

export interface DashboardStatus {
  notStarted: number
  inProgress: number
  completed: number
  linksIssued: number
}
