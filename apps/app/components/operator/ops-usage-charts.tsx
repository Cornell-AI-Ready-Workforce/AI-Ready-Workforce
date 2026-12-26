"use client"

import {
  Bar,
  BarChart,
  CartesianGrid,
  ReferenceLine,
  XAxis,
  YAxis,
  type BarShapeProps,
  type XAxisTickContentProps,
} from "recharts"

import {
  axisTicks,
  categoryLabel,
  categoryTone,
  formatDay,
  formatWeekday,
  niceMax,
  USAGE_METRICS,
  ZERO_METRIC,
  type UsageMetric,
} from "@/components/operator/ops-usage-format"
import { ChartContainer, ChartTooltip, ChartTooltipContent } from "@/components/ui/chart"
import type { OperatorSpendDaily, OperatorSpendMetric } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// Recharts is loaded with this module (ops-usage.tsx imports it lazily).
// Bars are drawn as stacks of small cells, as in the approved variant C mock.

interface ChartRow {
  date: string
  value: number
  /** Per-category values, in `categories` order. */
  parts: number[]
  day: OperatorSpendDaily
}

// Recharts 3 wraps ticks in `.recharts-cartesian-axis-tick-label`. The hover
// column uses the table-row tint, not ChartContainer's muted fill.
const CHART_CLASS = [
  "aspect-auto w-full tabular-nums",
  "[&_.recharts-cartesian-axis-tick-label_text]:fill-[var(--color-body)] [&_.recharts-cartesian-axis-tick-label_text]:font-mono [&_.recharts-cartesian-axis-tick-label_text]:text-[12px]",
  "[&_.recharts-label]:font-mono [&_.recharts-label]:text-[12px]",
  "[&_.recharts-rectangle.recharts-tooltip-cursor]:fill-[var(--color-accent-tint)]!",
].join(" ")
const NO_CHART_CONFIG = {}
const DOTTED = { stroke: "var(--color-chart-grid)", strokeWidth: 1.3, strokeDasharray: "0.1 5", strokeLinecap: "round" } as const
const BASELINE = { stroke: "var(--color-border-strong)" }

/** Which category owns each cell, bottom up, by the cumulative share at the cell's midpoint. */
function cellOwners(parts: number[], total: number, cells: number): number[] {
  const owners: number[] = []
  let owner = 0
  let reached = parts[0] ?? 0
  for (let cell = 0; cell < cells; cell++) {
    const position = ((cell + 0.5) / cells) * total
    while (owner < parts.length - 1 && reached < position) {
      owner++
      reached += parts[owner]
    }
    owners.push(owner)
  }
  return owners
}

function SegmentedBar({
  x,
  y,
  width,
  height,
  parts,
  fills,
  pitch,
  cell,
}: Pick<BarShapeProps, "x" | "y" | "width" | "height"> & {
  parts: number[]
  fills: string[]
  pitch: number
  cell: number
}) {
  const total = parts.reduce((sum, part) => sum + part, 0)
  if (!(height > 0) || !(total > 0)) return null
  const owners = cellOwners(parts, total, Math.max(1, Math.round(height / pitch)))
  const base = y + height
  return (
    <g>
      {owners.map((owner, index) => (
        <rect
          // Cells are positional; the stack redraws as a whole.
          key={index}
          x={x}
          y={base - (index + 1) * pitch + (pitch - cell)}
          width={width}
          height={cell}
          rx={1}
          className={fills[owner]}
        />
      ))}
    </g>
  )
}

/** First and last labels hug the plot edges on long ranges so they stay inside it. */
function DateTick({ x, y, payload, index, visibleTicksCount, edges }: XAxisTickContentProps & { edges: boolean }) {
  const anchor = edges && index === 0 ? "start" : edges && index === visibleTicksCount - 1 ? "end" : "middle"
  return (
    <text x={x} y={y} dy={12} textAnchor={anchor}>
      {formatDay(String(payload.value))}
    </text>
  )
}

/** Four evenly spaced dates, or every date for a week. */
function tickDates(days: OperatorSpendDaily[]): string[] {
  const count = days.length
  if (count <= 7) return days.map((day) => day.date)
  const indexes = new Set([0, 1, 2, 3].map((step) => Math.round((step * (count - 1)) / 3)))
  return [...indexes].map((index) => days[index].date)
}

function rowsFor(days: OperatorSpendDaily[], categories: string[], metric: UsageMetric): ChartRow[] {
  const spec = USAGE_METRICS[metric]
  return days.map((day) => {
    const parts = categories.map((category) => spec.value(day.by_category[category] ?? ZERO_METRIC))
    return { date: day.date, value: parts.reduce((sum, part) => sum + part, 0), parts, day }
  })
}

function TooltipRow({ swatch, label, value, total = false }: { swatch?: string; label: string; value: string; total?: boolean }) {
  return (
    <>
      <span className={cn("size-2.5 rounded-[2px]", swatch, total && "mt-1")} />
      <span className={cn("text-[var(--color-body)]", total && "mt-1 border-t border-[var(--color-border-default)] pt-1")}>
        {label}
      </span>
      <span
        className={cn(
          "text-right font-medium text-[var(--color-heading)]",
          total && "mt-1 border-t border-[var(--color-border-default)] pt-1",
        )}
      >
        {value}
      </span>
    </>
  )
}

function tooltipRow(item: { payload?: Record<string, unknown> }): ChartRow | undefined {
  return item.payload as ChartRow | undefined
}

const TOOLTIP_GRID = "grid w-full min-w-44 grid-cols-[10px_1fr_auto] items-center gap-x-2 gap-y-1 tabular-nums"

export function DailyUsageChart({
  days,
  categories,
  metric,
  total,
}: {
  days: OperatorSpendDaily[]
  categories: string[]
  metric: UsageMetric
  total: OperatorSpendMetric
}) {
  const spec = USAGE_METRICS[metric]
  const rows = rowsFor(days, categories, metric)
  const max = niceMax(Math.max(0, ...rows.map((row) => row.value)))
  const fills = categories.map((category) => categoryTone(category).fill)
  const gap = days.length <= 7 ? "29%" : days.length <= 30 ? "17%" : "14%"
  const first = days[0]?.date
  const last = days[days.length - 1]?.date

  return (
    <ChartContainer
      config={NO_CHART_CONFIG}
      role="img"
      aria-label={
        first && last
          ? `${spec.name} per day by category, ${formatDay(first)} to ${formatDay(last)}: ${spec.format(total)} total`
          : `${spec.name} per day by category`
      }
      className={cn(CHART_CLASS, "h-[316px] max-[760px]:h-[200px]")}
    >
      <BarChart data={rows} margin={{ top: 8, right: 0, bottom: 0, left: 0 }} barCategoryGap={gap}>
        <CartesianGrid vertical={false} {...DOTTED} />
        <XAxis
          dataKey="date"
          ticks={tickDates(days)}
          interval="preserveStartEnd"
          minTickGap={8}
          tickLine={false}
          axisLine={BASELINE}
          tick={(props: XAxisTickContentProps) => <DateTick {...props} edges={days.length > 7} />}
        />
        <YAxis
          width={72}
          domain={[0, max]}
          ticks={axisTicks(max, metric)}
          tickFormatter={spec.axis}
          tickLine={false}
          axisLine={false}
        />
        <ChartTooltip
          content={
            <ChartTooltipContent
              labelFormatter={(label) => formatWeekday(String(label))}
              formatter={(_value, _name, item) => {
                const row = tooltipRow(item)
                if (!row) return null
                return (
                  <div className={TOOLTIP_GRID}>
                    {categories.toReversed().map((category) => (
                      <TooltipRow
                        key={category}
                        swatch={categoryTone(category).swatch}
                        label={categoryLabel(category)}
                        value={spec.format(row.day.by_category[category] ?? ZERO_METRIC)}
                      />
                    ))}
                    <TooltipRow label="Total" value={spec.format(row.day.total)} total />
                  </div>
                )
              }}
            />
          }
        />
        <Bar
          dataKey="value"
          isAnimationActive={false}
          shape={(props: BarShapeProps) => (
            <SegmentedBar {...props} parts={(props.payload as ChartRow).parts} fills={fills} pitch={6} cell={4} />
          )}
        />
      </BarChart>
    </ChartContainer>
  )
}

export function CategoryUsageChart({
  days,
  category,
  metric,
}: {
  days: OperatorSpendDaily[]
  category: string
  metric: UsageMetric
}) {
  const spec = USAGE_METRICS[metric]
  const rows = rowsFor(days, [category], metric)
  const peak = Math.max(0, ...rows.map((row) => row.value))
  const max = niceMax(peak)
  const tone = categoryTone(category)
  const first = days[0]?.date
  const last = days[days.length - 1]?.date

  return (
    <ChartContainer
      config={NO_CHART_CONFIG}
      role="img"
      aria-label={`${categoryLabel(category)} ${spec.name.toLowerCase()} per day`}
      className={cn(CHART_CLASS, "h-[148px]")}
    >
      <BarChart data={rows} margin={{ top: 24, right: 0, bottom: 0, left: 0 }} barCategoryGap={days.length <= 7 ? "35%" : "25%"}>
        <YAxis hide domain={[0, max]} />
        <ReferenceLine
          y={max}
          {...DOTTED}
          // The scale of this chart: each category has its own, and one without a value has none.
          label={
            peak > 0
              ? { value: spec.axis(max), position: "insideBottomRight", offset: 0, dy: -7, fill: "var(--color-body)" }
              : undefined
          }
        />
        <XAxis
          dataKey="date"
          ticks={first && last ? [first, last] : []}
          interval={0}
          tickLine={false}
          axisLine={BASELINE}
          tick={(props: XAxisTickContentProps) => <DateTick {...props} edges />}
        />
        <ChartTooltip
          content={
            <ChartTooltipContent
              labelFormatter={(label) => formatWeekday(String(label))}
              formatter={(_value, _name, item) => {
                const row = tooltipRow(item)
                if (!row) return null
                return (
                  <div className={TOOLTIP_GRID}>
                    <TooltipRow
                      swatch={tone.swatch}
                      label={categoryLabel(category)}
                      value={spec.format(row.day.by_category[category] ?? ZERO_METRIC)}
                    />
                  </div>
                )
              }}
            />
          }
        />
        <Bar
          dataKey="value"
          isAnimationActive={false}
          shape={(props: BarShapeProps) => (
            <SegmentedBar {...props} parts={(props.payload as ChartRow).parts} fills={[tone.fill]} pitch={4} cell={2.6} />
          )}
        />
      </BarChart>
    </ChartContainer>
  )
}
