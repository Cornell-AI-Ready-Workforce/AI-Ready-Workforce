// Non-component exports for the ops Usage page, kept out of the component
// files so those export only components (Fast Refresh).

import { formatCount } from "@/components/portal/portal-format"
import type { OperatorSpendMetric } from "@/lib/aiw/types"

export type UsageMetric = "spend" | "tokens" | "calls"

export const ZERO_METRIC: OperatorSpendMetric = {
  spend_usd: "0",
  input_tokens: 0,
  output_tokens: 0,
  calls: 0,
  unpriced_calls: 0,
}

const CATEGORY_LABEL: Record<string, string> = {
  assistant: "Assistant",
  scoring: "Scoring",
  feedback: "Feedback",
  transcription: "Transcription",
  generation: "Generation",
}

/** Unmapped purposes keep their raw key as the label. */
export function categoryLabel(category: string): string {
  return CATEGORY_LABEL[category] ?? category
}

export interface CategoryTone {
  fill: string
  swatch: string
}

// Colour follows the category, never its position (DESIGN.md portal
// categorical palette). Every unmapped purpose shares the neutral.
const CATEGORY_TONE: Record<string, CategoryTone> = {
  assistant: { fill: "fill-chart-cat-1", swatch: "bg-chart-cat-1" },
  scoring: { fill: "fill-chart-cat-2", swatch: "bg-chart-cat-2" },
  feedback: { fill: "fill-chart-cat-3", swatch: "bg-chart-cat-3" },
  transcription: { fill: "fill-chart-cat-4", swatch: "bg-chart-cat-4" },
  generation: { fill: "fill-chart-cat-5", swatch: "bg-chart-cat-5" },
}
const OTHER_TONE: CategoryTone = { fill: "fill-chart-cat-other", swatch: "bg-chart-cat-other" }

export function categoryTone(category: string): CategoryTone {
  return CATEGORY_TONE[category] ?? OTHER_TONE
}

// Rounds the exact decimal string to cents half-up (never through Number(),
// which loses precision). A non-zero amount that rounds to $0.00 is "<$0.01".
export function formatUsd(value: string): string {
  const [whole, fraction = ""] = value.split(".")
  const padded = fraction.padEnd(3, "0")
  const hundred = BigInt(100)
  let cents = BigInt(whole || "0") * hundred + BigInt(padded.slice(0, 2))
  if (padded[2] >= "5") {
    cents += BigInt(1)
  }
  if (cents === BigInt(0)) {
    return /[1-9]/.test(value) ? "<$0.01" : "$0.00"
  }
  const dollars = cents / hundred
  const remainder = cents % hundred
  return `$${dollars.toLocaleString("en-US")}.${remainder.toString().padStart(2, "0")}`
}

/** Axis values are JS numbers, so they format directly; a third decimal keeps $0.025 exact. */
export function formatAxisUsd(value: number): string {
  if (value > 0 && value < 0.01) return "<$0.01"
  return `$${value.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 3 })}`
}

const COMPACT = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 })

/** Token counts: 999, 340K, 1.2M. */
export function formatCompact(value: number): string {
  return COMPACT.format(value)
}

/**
 * Spend over priced calls only, because unpriced calls carry no spend. Rounds
 * half-up to 3 decimals in exact integer arithmetic; a non-zero value that
 * rounds to $0.000 is "<$0.001".
 */
export function formatSpendPerCall(metric: OperatorSpendMetric): string {
  const priced = metric.calls - metric.unpriced_calls
  if (priced <= 0) return "$0.000"
  const [whole, fraction = ""] = metric.spend_usd.split(".")
  const amount = BigInt(`${whole || "0"}${fraction}`)
  const divisor = BigInt(10) ** BigInt(fraction.length) * BigInt(priced)
  const two = BigInt(2)
  const thousandths = (amount * BigInt(1000) * two + divisor) / (divisor * two)
  if (thousandths === BigInt(0)) {
    return amount > BigInt(0) ? "<$0.001" : "$0.000"
  }
  const thousand = BigInt(1000)
  const dollars = thousandths / thousand
  const remainder = thousandths % thousand
  return `$${dollars.toLocaleString("en-US")}.${remainder.toString().padStart(3, "0")}`
}

export interface UsageMetricSpec {
  value: (metric: OperatorSpendMetric) => number
  format: (metric: OperatorSpendMetric) => string
  axis: (value: number) => string
  /** Label above the hero total. */
  hero: string
  /** Name in the chart's accessible label. */
  name: string
}

const tokens = (metric: OperatorSpendMetric) => metric.input_tokens + metric.output_tokens

export const USAGE_METRICS: Record<UsageMetric, UsageMetricSpec> = {
  spend: {
    value: (metric) => Number(metric.spend_usd),
    format: (metric) => formatUsd(metric.spend_usd),
    axis: formatAxisUsd,
    hero: "Estimated at list price",
    name: "Spend",
  },
  tokens: {
    value: tokens,
    format: (metric) => formatCompact(tokens(metric)),
    axis: formatCompact,
    hero: "Tokens",
    name: "Tokens",
  },
  calls: {
    value: (metric) => metric.calls,
    format: (metric) => formatCount(metric.calls),
    axis: (value) => (value >= 10_000 ? formatCompact(value) : formatCount(value)),
    hero: "Calls",
    name: "Calls",
  },
}

/** Rounds a peak up to 1, 2, 2.5, 4, 5 or 8 × a power of ten; an empty series gets 1. */
export function niceMax(peak: number): number {
  if (!(peak > 0)) return 1
  const exponent = 10 ** Math.floor(Math.log10(peak))
  const fraction = peak / exponent
  const step = [1, 2, 2.5, 4, 5, 8].find((candidate) => fraction <= candidate) ?? 10
  return step * exponent
}

/**
 * True when the axis prints `value` as it is: spend to three decimals from one
 * cent up, token counts and calls from 10,000 up to one decimal of their unit.
 */
function printsExactly(value: number, metric: UsageMetric): boolean {
  if (metric === "spend") return value >= 0.01 && Number.isInteger(Number((value * 1000).toFixed(4)))
  const compact = metric === "tokens" || value >= 10_000
  const unit = (compact && [1e9, 1e6, 1e3].find((candidate) => value >= candidate)) || 1
  return Number.isInteger(value) && Number.isInteger(Number(((value / unit) * 10).toFixed(4)))
}

/**
 * Gridlines of the daily chart: quarters of the maximum when each one is a whole
 * number of cents, or a count of two digits, else halves when the axis prints the
 * half exactly, else the maximum alone. Below one cent each step would print the
 * same "<$0.01", so a spend maximum there stands alone.
 */
export function axisTicks(max: number, metric: UsageMetric): number[] {
  if (metric === "spend" && max < 0.01) return [0, max]
  const quarter = max / 4
  const exact =
    metric === "spend"
      ? Number.isInteger(Number((quarter * 100).toFixed(4)))
      : Number.isInteger(quarter) && Number(quarter.toPrecision(2)) === quarter
  if (exact) return [0, quarter, quarter * 2, quarter * 3, max]
  return printsExactly(max / 2, metric) ? [0, max / 2, max] : [0, max]
}

// The API sends New York calendar dates ("2026-09-30"); format them as dates,
// not instants, so the viewer's time zone cannot shift the day.
const DAY = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" })
const WEEKDAY = new Intl.DateTimeFormat("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" })

/** "Sep 30" */
export function formatDay(isoDate: string): string {
  return DAY.format(new Date(`${isoDate}T00:00:00Z`))
}

/** "Wed, Sep 30" */
export function formatWeekday(isoDate: string): string {
  return WEEKDAY.format(new Date(`${isoDate}T00:00:00Z`))
}
