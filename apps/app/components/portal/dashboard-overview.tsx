"use client"

import { useState } from "react"

import type { DashboardBatchSplit, DashboardDay } from "@/components/portal/dashboard-types"
import { formatCount, formatPercent } from "@/components/portal/portal-format"
import { SectionTitle } from "@/components/portal/portal-page"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { cn } from "@/lib/utils"

export interface CompletedHeroProps {
  completed: number
  batches: DashboardBatchSplit[]
}

/** Hero "Completed" number with per-batch split bars, largest first. */
export function CompletedHero({ completed, batches }: CompletedHeroProps) {
  const total = batches.reduce((sum, batch) => sum + batch.completed, 0)
  const sorted = batches.toSorted((a, b) => b.completed - a.completed)

  return (
    <div>
      <div className="flex items-center text-portal-label text-[var(--color-body)] uppercase">Completed</div>
      <div className="mt-2 text-portal-hero tabular-nums text-[var(--color-heading)] max-[760px]:text-[52px]">
        {formatCount(completed)}
      </div>
      <div className="mt-8 flex flex-col gap-[22px]">
        {sorted.map((batch, index) => (
          <div key={batch.label} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1">
            <span className="min-w-0 truncate text-[var(--color-heading)]">{batch.label}</span>
            <span className="tabular-nums text-[var(--color-heading)]">{formatCount(batch.completed)}</span>
            <span aria-hidden="true" className="relative col-span-2 mt-1 h-[5px]">
              <span className="absolute inset-x-0 top-0.5 h-px bg-[var(--color-border-default)]" />
              <span
                className={cn(
                  "absolute inset-y-0 left-0 z-[1] rounded-full",
                  index === 0 ? "bg-[var(--color-chart-bar)]" : "bg-[var(--color-border-strong)]",
                )}
                style={{ width: `${total ? (batch.completed / total) * 100 : 0}%` }}
              />
            </span>
            <span className="col-span-2 mt-1 text-portal-small tabular-nums text-[var(--color-body)]">
              {formatPercent(batch.completed, total)} of completed · {formatCount(batch.invited)} invited
            </span>
          </div>
        ))}
      </div>
    </div>
  )
}

type Series = "entered" | "completed"

const SERIES_OPTIONS = [
  { value: "entered", label: "entered" },
  { value: "completed", label: "completed" },
] as const

// Smooth Catmull-Rom path through the daily points in a viewBox of
// `days × 100`, ported from the approved mock so the curve matches it.
function chartPaths(values: number[], max: number) {
  const points = values.map((value, index) => [index + 0.5, 100 - (value / max) * 100] as const)
  const clamp = (y: number) => Math.max(0, Math.min(100, y))
  let line = `M${points[0][0]},${points[0][1]}`
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[i - 1] ?? points[i]
    const p1 = points[i]
    const p2 = points[i + 1]
    const p3 = points[i + 2] ?? p2
    line += ` C${p1[0] + (p2[0] - p0[0]) / 6},${clamp(p1[1] + (p2[1] - p0[1]) / 6)} ${p2[0] - (p3[0] - p1[0]) / 6},${clamp(p2[1] - (p3[1] - p1[1]) / 6)} ${p2[0]},${p2[1]}`
  }
  const last = points[points.length - 1]
  return { line, area: `${line} L${last[0]},100 L${points[0][0]},100 Z` }
}

function axisMax(peak: number): number {
  if (peak <= 4) return 4
  if (peak <= 10) return 10
  if (peak <= 20) return 20
  if (peak <= 40) return 40
  return Math.ceil(peak / 20) * 20
}

export interface DailyChartProps {
  /** One entry per day in the selected range, oldest first. */
  days: DashboardDay[]
}

/** "Daily" area chart with the entered / completed toggle. */
export function DailyChart({ days }: DailyChartProps) {
  const [series, setSeries] = useState<Series>("completed")
  const values = days.map((day) => day[series])
  const max = axisMax(Math.max(...values, 1))
  // An empty range has no curve; chartPaths needs at least one point.
  const paths = values.length > 0 ? chartPaths(values, max) : null
  const total = values.reduce((sum, value) => sum + value, 0)
  const first = days[0]?.label ?? ""
  const middle = days[Math.floor(days.length / 2)]?.label ?? ""
  const last = days[days.length - 1]?.label ?? ""
  const gridlines = [
    { position: "top-0", value: max },
    { position: "top-1/2", value: Math.round(max / 2) },
    { position: "top-full", value: 0 },
  ]

  return (
    <div>
      <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2.5">
        <SectionTitle>Daily</SectionTitle>
        <SegmentedControl label="Series" options={SERIES_OPTIONS} value={series} onValueChange={setSeries} small />
      </div>
      <div
        role="img"
        aria-label={
          paths
            ? `${series === "entered" ? "Entered" : "Completed"} per day, ${first} to ${last}: ${total} total`
            : "No days in range"
        }
      >
        <div className="relative ml-9 h-60 max-[760px]:h-[180px]">
          {gridlines.map((gridline) => (
            <div
              key={gridline.position}
              className={cn("absolute inset-x-0 h-0 border-t border-[var(--color-border-default)]", gridline.position)}
            >
              <span className="absolute -left-9 w-7 -translate-y-1/2 text-right text-portal-micro tabular-nums text-[var(--color-body)]">
                {gridline.value}
              </span>
            </div>
          ))}
          {paths ? (
            <svg
              viewBox={`0 0 ${values.length} 100`}
              preserveAspectRatio="none"
              aria-hidden="true"
              className="absolute inset-0 size-full overflow-visible"
            >
              <path d={paths.area} fill="var(--color-chart-area)" stroke="none" />
              <path
                d={paths.line}
                fill="none"
                stroke="var(--color-accent)"
                strokeWidth="2"
                vectorEffect="non-scaling-stroke"
                strokeLinejoin="round"
              />
            </svg>
          ) : null}
        </div>
        <div
          aria-hidden="true"
          className="mt-2 ml-9 grid h-5 grid-cols-3 text-portal-micro tracking-[0.06em] whitespace-nowrap text-[var(--color-body)] uppercase"
        >
          <span>{first}</span>
          <span className="text-center">{middle}</span>
          <span className="text-right">{last}</span>
        </div>
      </div>
    </div>
  )
}
