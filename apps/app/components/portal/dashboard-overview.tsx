"use client"

import { useState, type PointerEvent } from "react"

import type { DashboardBatchSplit, DashboardDay } from "@/components/portal/dashboard-types"
import { formatCount, formatPercent } from "@/components/portal/portal-format"
import { SectionTitle } from "@/components/portal/portal-page"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { SplitBar } from "@/components/portal/split-bar"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

export interface CompletedHeroProps {
  completed: number
  batches: DashboardBatchSplit[]
  /** First and last day of the range that the number covers. */
  from: string
  to: string
}

/** Hero "Completed" number with per-batch split bars, largest first. */
export function CompletedHero({ completed, batches, from, to }: CompletedHeroProps) {
  const total = batches.reduce((sum, batch) => sum + batch.completed, 0)
  const sorted = batches.toSorted((a, b) => b.completed - a.completed)

  return (
    <div>
      <div className="flex min-h-[30px] items-center justify-between gap-3 text-[var(--color-body)]">
        <span className="text-portal-label uppercase">Completed</span>
        <span className="text-portal-small tabular-nums">
          {from} to {to}
        </span>
      </div>
      <div className="mt-3.5 text-portal-hero tabular-nums text-[var(--color-heading)] max-[760px]:text-[52px]">
        {formatCount(completed)}
      </div>
      <div className="mt-8 flex flex-col gap-[22px]">
        {sorted.map((batch, index) => (
          <div key={batch.label} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1">
            <span className="min-w-0 truncate text-[var(--color-heading)]">{batch.label}</span>
            <span className="tabular-nums text-[var(--color-heading)]">{formatCount(batch.completed)}</span>
            <SplitBar className="col-span-2 mt-1" part={batch.completed} whole={total} leading={index === 0} />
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

/** Gridline step: a round whole number of people that gives four or five steps. */
function axisStep(peak: number): number {
  const steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000]
  return steps.find((step) => peak <= step * 5) ?? Math.ceil(peak / 5)
}

/** Days that carry a date label: evenly spaced from the first day, plus the last day. */
function labelledDays(count: number): number[] {
  const step = count <= 7 ? 1 : count <= 30 ? 6 : 15
  const indexes: number[] = []
  for (let index = 0; index < count - 1; index += step) indexes.push(index)
  return [...indexes, count - 1]
}

export interface DailyChartProps {
  /** One entry per day in the selected range, oldest first. */
  days: DashboardDay[]
}

/**
 * Both counts of the marked day; `flip` opens it to the left in the right half.
 * On a narrow plot it does not fit beside the day, so it sits at the far edge.
 */
function DayTooltip({ day, series, flip }: { day: DashboardDay; series: Series; flip: boolean }) {
  return (
    <div
      className={cn(
        "absolute top-3 z-10 grid w-40 gap-1 rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-2 text-portal-small tabular-nums shadow-lg",
        flip
          ? "left-0 @min-[500px]:right-full @min-[500px]:left-auto @min-[500px]:mr-2"
          : "right-0 @min-[500px]:right-auto @min-[500px]:left-full @min-[500px]:ml-2",
      )}
    >
      <span className="font-medium text-[var(--color-heading)]">{day.label}</span>
      {SERIES_OPTIONS.map((option) => (
        <span
          key={option.value}
          className={cn(
            "flex justify-between capitalize",
            option.value === series ? "font-medium text-[var(--color-heading)]" : "text-[var(--color-body)]",
          )}
        >
          <span>{option.label}</span>
          <span>{formatCount(day[option.value])}</span>
        </span>
      ))}
    </div>
  )
}

/** Horizontal gridlines with their values, from `max` down to 0. */
function ChartGrid({ max, step }: { max: number; step: number }) {
  const gridlines = Array.from({ length: max / step }, (_, index) => max - index * step)
  return (
    <div className="absolute inset-0 flex flex-col border-b border-[var(--color-border-strong)]">
      {gridlines.map((value) => (
        <div key={value} className="relative flex-1 border-t border-[var(--color-border-default)]">
          <span className="absolute top-0 -left-9 w-7 -translate-y-1/2 text-right text-portal-micro tabular-nums text-[var(--color-body)]">
            {value}
          </span>
        </div>
      ))}
      <span className="absolute bottom-0 -left-9 w-7 translate-y-1/2 text-right text-portal-micro tabular-nums text-[var(--color-body)]">
        0
      </span>
    </div>
  )
}

/** The marked day: the selected day gets a rule, and the highest day gets its value. */
function DayMark({ index, count, value, max, hovered }: {
  index: number
  count: number
  value: number
  max: number
  hovered: boolean
}) {
  const x = `${((index + 0.5) / count) * 100}%`
  const y = `${100 - (value / max) * 100}%`
  return (
    <svg aria-hidden="true" className="absolute inset-0 size-full overflow-visible">
      {hovered ? <line x1={x} x2={x} y1="0" y2="100%" stroke="var(--color-border-strong)" /> : null}
      <circle cx={x} cy={y} r="4.5" fill="var(--color-accent)" stroke="var(--color-canvas)" strokeWidth="2" />
      {hovered ? null : (
        <text
          x={x}
          y={y}
          dy="-12"
          // Near the left edge a centred value would touch the axis number.
          textAnchor={(index + 0.5) / count < 0.05 ? "start" : "middle"}
          className="fill-[var(--color-heading)] text-portal-small font-medium tabular-nums"
        >
          {value}
        </text>
      )}
    </svg>
  )
}

/** The plot's keyboard and screen reader control: the arrow keys select a day. */
function DayInput({ days, index, onSelect }: { days: DashboardDay[]; index: number; onSelect: (index: number | null) => void }) {
  const day = days[index]
  return (
    <Input
      type="range"
      aria-label="Day"
      aria-valuetext={`${day.label}: ${formatCount(day.entered)} entered, ${formatCount(day.completed)} completed`}
      min={0}
      max={days.length - 1}
      value={index}
      onChange={(event) => onSelect(Number(event.target.value))}
      onFocus={() => onSelect(index)}
      onBlur={() => onSelect(null)}
      className="sr-only size-px border-0 p-0"
    />
  )
}

/** "Daily" area chart with the entered / completed toggle. */
export function DailyChart({ days }: DailyChartProps) {
  const [series, setSeries] = useState<Series>("completed")
  const [hovered, setHovered] = useState<number | null>(null)
  const values = days.map((day) => day[series])
  // At least 1, so a range without people keeps a scale and gets no peak mark.
  const peak = Math.max(...values, 1)
  const step = axisStep(peak)
  const max = step * Math.max(4, Math.ceil(peak / step))
  // An empty range has no curve; chartPaths needs at least one point.
  const paths = values.length > 0 ? chartPaths(values, max) : null
  const total = values.reduce((sum, value) => sum + value, 0)
  const first = days[0]?.label ?? ""
  const last = days[days.length - 1]?.label ?? ""
  const labelledIndexes = labelledDays(days.length)
  const labelled = new Set(labelledIndexes)
  // A shorter range can load while the pointer is still on a later day.
  const hoveredDay = hovered !== null && hovered < days.length ? hovered : null
  // The marked day: the day the pointer or the arrow keys select, else the highest day.
  const marked = hoveredDay ?? values.indexOf(peak)

  function trackPointer(event: PointerEvent<HTMLDivElement>) {
    const box = event.currentTarget.getBoundingClientRect()
    const index = Math.floor(((event.clientX - box.left) / box.width) * days.length)
    setHovered(Math.max(0, Math.min(days.length - 1, index)))
  }

  return (
    <div className="flex h-full flex-col">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-2.5">
        <SectionTitle>Daily</SectionTitle>
        <SegmentedControl label="Series" options={SERIES_OPTIONS} value={series} onValueChange={setSeries} small />
      </div>
      <div className="relative flex flex-1 flex-col rounded-[var(--radius-control)] has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-[var(--color-accent)] has-focus-visible:outline-solid">
        {paths ? <DayInput days={days} index={hoveredDay ?? days.length - 1} onSelect={setHovered} /> : null}
        <div
          role="img"
          aria-label={
            paths
              ? `${series === "entered" ? "Entered" : "Completed"} per day, ${first} to ${last}: ${total} total`
              : "No days in range"
          }
          className="flex flex-1 flex-col"
        >
          <div
            className="@container relative ml-9 min-h-60 flex-1 max-[760px]:min-h-[180px]"
            onPointerMove={paths ? trackPointer : undefined}
            onPointerLeave={() => setHovered(null)}
          >
            <ChartGrid max={max} step={step} />
            {paths ? (
              <>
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
                {marked >= 0 ? (
                  <DayMark index={marked} count={values.length} value={values[marked]} max={max} hovered={hoveredDay !== null} />
                ) : null}
                <div className="absolute inset-0 flex">
                  {days.map((day, index) => (
                    <div key={day.label} className="min-w-0 flex-1 @min-[500px]:relative">
                      {index === hoveredDay ? <DayTooltip day={day} series={series} flip={index >= days.length / 2} /> : null}
                    </div>
                  ))}
                </div>
              </>
            ) : null}
          </div>
          {/* One cell per day, so each label sits under its own point. */}
          <div
            aria-hidden="true"
            className="@container ml-9 flex h-7 text-portal-micro tracking-[0.06em] whitespace-nowrap text-[var(--color-body)] uppercase"
          >
            {days.map((day, index) => (
              <div
                key={day.label}
                className={cn(
                  "flex min-w-0 flex-1 flex-col items-center",
                  // The last label is right-aligned, so on a narrow chart it reaches the one before it.
                  days.length > 7 && index === labelledIndexes.at(-2) && "@max-[500px]:invisible",
                )}
              >
                {labelled.has(index) ? (
                  <>
                    <span className="h-1.5 w-px shrink-0 bg-[var(--color-border-strong)]" />
                    <span className={cn("mt-0.5", index === days.length - 1 && days.length > 7 && "self-end")}>{day.label}</span>
                  </>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
