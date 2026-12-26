"use client"

import { lazy, Suspense, useState } from "react"

import { Button } from "@/components/ui/button"
import { ChartContainer, ChartLegend, ChartLegendContent } from "@/components/ui/chart"
import type { ChartConfig } from "@/components/ui/chart"
import { useIsMobile } from "@/hooks/use-mobile"
import { fiveScale } from "@/lib/dimension-labels"
import type { FeedbackCondition } from "@/lib/aiw/types"

// Dual-attempt comparison chart (WS16 R-1, the candidate panel of the report redesign mockup).
// Grouped columns compare Task 1 vs Task 2 across the union of dimensions
// scored in either attempt, omitting the bar for a missing score. Presentational
// and data-ready: it takes nullable prior/current normalized (0–1) scores as
// typed props and renders each present score through fiveScale, so no decimal
// can leak onto the surface. The mockup's per-dimension weight
// annotation under Discernment is intentionally dropped (OD2b). Built on the
// shared chart primitive (ChartContainer + token-backed Recharts), with a
// visually-hidden data table as the screen-reader-accessible equivalent.
//
// Wired into session-feedback-view (WS16 R-1): the debrief DTO serializes
// FluencyDimensionSection.prior_attempt_score, so each section scored in either
// attempt contributes its available attempt-1 (prior) and/or attempt-2 (current)
// bar. The caller renders this chart only when at least one prior-attempt score
// establishes that the debrief is an attempt comparison.

export interface AttemptComparisonDimension {
  key: string
  label: string
  /** Normalized 0–1 score for the first attempt. */
  attempt1: number | null
  /** Normalized 0–1 score for the second attempt. */
  attempt2: number | null
}

interface AttemptComparisonRow {
  key: string
  label: string
  attempt1: number | null
  attempt2: number | null
}

type AttemptHighlight = "attempt1" | "attempt2" | "both"

const CHART_CONFIG: ChartConfig = {
  attempt1: { label: "Task 1", color: "var(--color-accent-soft)" },
  attempt2: { label: "Task 2", color: "var(--color-accent)" },
}

// On phones the dimension names tilt so each shows in full without overlap.
// The axis grows to the longest name, at about 0.6 em per character of the
// 12 px tick text, and the chart grows by the same amount.
const TILT_ANGLE = -40
const DEFAULT_AXIS_HEIGHT = 30

function tiltedAxisHeight(rows: AttemptComparisonRow[]): number {
  const longest = Math.max(...rows.map((row) => row.label.length))
  return Math.ceil(longest * 7.2 * Math.sin((-TILT_ANGLE * Math.PI) / 180)) + 16
}

const AttemptComparisonColumns = lazy(async () => {
  const { BarChart, Bar, XAxis, YAxis, CartesianGrid, LabelList } = await import("recharts")

  return {
    default: function AttemptComparisonColumns({
      rows,
      highlight,
    }: {
      rows: AttemptComparisonRow[]
      highlight: AttemptHighlight
    }) {
      const attempt1Opacity = highlight === "attempt2" ? 0.18 : 1
      const attempt2Opacity = highlight === "attempt1" ? 0.18 : 1
      const axisHeight = useIsMobile() ? tiltedAxisHeight(rows) : null
      return (
        <ChartContainer
          aria-hidden="true"
          className="h-[240px] w-full"
          style={axisHeight == null ? undefined : { height: 240 - DEFAULT_AXIS_HEIGHT + axisHeight }}
          config={CHART_CONFIG}
        >
          <BarChart data={rows} margin={{ left: 8, right: 12, top: 16, bottom: 8 }}>
            <CartesianGrid vertical={false} stroke="var(--color-border-default)" />
            <XAxis
              dataKey="label"
              interval={0}
              tickLine={false}
              axisLine={false}
              tick={{ fontSize: 12, fill: "var(--color-muted)" }}
              {...(axisHeight == null ? {} : { angle: TILT_ANGLE, textAnchor: "end", height: axisHeight })}
            />
            <YAxis
              domain={[0, 5]}
              ticks={[1, 2, 3, 4, 5]}
              tickLine={false}
              axisLine={false}
              width={20}
              tick={{ fontSize: 12, fill: "var(--color-muted)" }}
            />
            <ChartLegend content={<ChartLegendContent />} />
            <Bar dataKey="attempt1" fill="var(--color-accent-soft)" fillOpacity={attempt1Opacity}>
              <LabelList
                dataKey="attempt1"
                position="top"
                fill="var(--color-heading)"
                fillOpacity={attempt1Opacity}
                fontSize={12}
              />
            </Bar>
            <Bar dataKey="attempt2" fill="var(--color-accent)" fillOpacity={attempt2Opacity}>
              <LabelList
                dataKey="attempt2"
                position="top"
                fill="var(--color-heading)"
                fillOpacity={attempt2Opacity}
                fontSize={12}
              />
            </Bar>
          </BarChart>
        </ChartContainer>
      )
    },
  }
})

// Names what the two columns are a movement BETWEEN, which differs by pilot
// arm: the treatment arms moved after reading AI feedback, the control arm only
// between the two tasks. Naming it "after feedback" for a control participant
// would describe feedback they were never shown.
const MOVEMENT_HEADING: Record<FeedbackCondition, string> = {
  ai_feedback: "Change after feedback",
  ai_feedback_chat: "Change after feedback",
  self_reflection: "Change between tasks",
}

const HIGHLIGHT_OPTIONS: Array<{ value: AttemptHighlight; label: string }> = [
  { value: "attempt1", label: "Task 1" },
  { value: "attempt2", label: "Task 2" },
  { value: "both", label: "Both" },
]

export function AttemptComparisonChart({
  dimensions,
  feedbackCondition,
}: {
  dimensions: AttemptComparisonDimension[]
  feedbackCondition: FeedbackCondition
}) {
  const [highlight, setHighlight] = useState<AttemptHighlight>("both")
  if (dimensions.length === 0) return null

  const rows: AttemptComparisonRow[] = dimensions.map((dimension) => ({
    key: dimension.key,
    label: dimension.label,
    attempt1: dimension.attempt1 == null ? null : fiveScale(dimension.attempt1),
    attempt2: dimension.attempt2 == null ? null : fiveScale(dimension.attempt2),
  }))

  return (
    <section
      className="flex flex-col gap-3 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-6 py-5"
      aria-labelledby="attempt-comparison-heading"
    >
      <h3 id="attempt-comparison-heading" className="text-[15px] font-medium text-[var(--color-heading)]">
        {MOVEMENT_HEADING[feedbackCondition]}
      </h3>
      <table className="sr-only">
        <caption>Task 1 and Task 2 scores by dimension, out of 5</caption>
        <thead>
          <tr>
            <th scope="col">Dimension</th>
            <th scope="col">Task 1</th>
            <th scope="col">Task 2</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.key}>
              <th scope="row">{row.label}</th>
              <td>{row.attempt1 == null ? "Not yet observed" : `${row.attempt1} out of 5`}</td>
              <td>{row.attempt2 == null ? "Not yet observed" : `${row.attempt2} out of 5`}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Suspense fallback={<div aria-hidden="true" className="h-[240px] w-full" />}>
        <AttemptComparisonColumns rows={rows} highlight={highlight} />
      </Suspense>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Highlight attempt">
        {HIGHLIGHT_OPTIONS.map((option) => (
          <Button
            key={option.value}
            type="button"
            size="sm"
            variant={highlight === option.value ? "ghost" : "neutral"}
            aria-pressed={highlight === option.value}
            onClick={() => setHighlight(option.value)}
          >
            {option.label}
          </Button>
        ))}
      </div>
    </section>
  )
}
