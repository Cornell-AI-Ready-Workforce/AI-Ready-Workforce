"use client"

import { lazy, Suspense, useState } from "react"
import { useSearchParams } from "next/navigation"

import { OperatorLoading, useOperatorQuery } from "@/components/operator/operator-query"
import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import {
  categoryLabel,
  categoryTone,
  formatCompact,
  formatDay,
  formatSpendPerCall,
  formatUsd,
  USAGE_METRICS,
  ZERO_METRIC,
  type UsageMetric,
} from "@/components/operator/ops-usage-format"
import {
  formatCount,
  formatPercent,
  numericCellClassName,
  portalFixedTableClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import {
  PageHead,
  PageTitle,
  PortalPage,
  PortalSection,
  RuledBlock,
  SectionTitle,
  SubLine,
} from "@/components/portal/portal-page"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { StatusBadge } from "@/components/ui/status-badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { fetchOperatorSpend, operatorErrorMessage } from "@/lib/aiw/operator-client"
import { describeOperatorTenantStatus } from "@/lib/aiw/status-display"
import type { OperatorSpendDays, OperatorSpendMetric, OperatorSpendResponse } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// Ops portal "Usage" page (approved variant C): LLM spend, tokens and calls
// over the last 7, 30 or 90 New York days. The period lives in `?days=` so it
// survives a reload.

const DailyUsageChart = lazy(async () => ({ default: (await import("@/components/operator/ops-usage-charts")).DailyUsageChart }))
const CategoryUsageChart = lazy(async () => ({
  default: (await import("@/components/operator/ops-usage-charts")).CategoryUsageChart,
}))

const PERIOD_OPTIONS = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
] as const

const METRIC_OPTIONS = [
  { value: "spend", label: "Spend" },
  { value: "tokens", label: "Tokens" },
  { value: "calls", label: "Calls" },
] as const

/** A missing or unknown `days` reads as the 30-day default. */
function periodFrom(param: string | null): OperatorSpendDays {
  return param === "7" ? 7 : param === "90" ? 90 : 30
}

function Swatch({ category }: { category: string }) {
  return <span aria-hidden="true" className={cn("size-2.5 shrink-0 rounded-[2px]", categoryTone(category).swatch)} />
}

// Six columns; 3 below 1100 px and 2 below 760 px. Same rule pattern as the
// dashboard StatStrip, duplicated because that strip is five fixed stats.
const STAT_CELL = [
  "min-w-0 border-[var(--color-border-default)] px-5 py-[18px]",
  "min-[1101px]:border-r min-[1101px]:first:pl-0 min-[1101px]:last:border-r-0",
  "min-[761px]:max-[1100px]:border-r min-[761px]:max-[1100px]:[&:nth-child(3n)]:border-r-0 min-[761px]:max-[1100px]:[&:nth-child(3n+1)]:pl-0 min-[761px]:max-[1100px]:[&:nth-child(-n+3)]:border-b",
  "max-[760px]:border-r max-[760px]:border-b max-[760px]:p-3.5 max-[760px]:even:border-r-0 max-[760px]:odd:pl-0 max-[760px]:[&:nth-last-child(-n+2)]:border-b-0",
].join(" ")

function UsageStats({ total }: { total: OperatorSpendResponse["total"] }) {
  const stats = [
    { label: "Calls", value: formatCount(total.calls) },
    { label: "Input tokens", value: formatCompact(total.input_tokens) },
    { label: "Output tokens", value: formatCompact(total.output_tokens) },
    { label: "Unpriced calls", value: formatCount(total.unpriced_calls) },
    { label: "Missing attribution", value: formatCount(total.missing_attribution_rejections) },
    { label: "Spend per call", value: formatSpendPerCall(total) },
  ]
  return (
    <dl className="m-0 grid grid-cols-6 border-y border-[var(--color-border-default)] max-[1100px]:grid-cols-3 max-[760px]:grid-cols-2">
      {stats.map((stat) => (
        <div key={stat.label} className={STAT_CELL}>
          <dt className="text-portal-small text-[var(--color-body)]">{stat.label}</dt>
          <dd className="m-0 mt-2 text-portal-stat whitespace-nowrap tabular-nums text-[var(--color-heading)] max-[760px]:text-[26px]">
            {stat.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function ChartFallback({ className }: { className: string }) {
  return <div aria-hidden="true" className={cn("w-full", className)} />
}

function MetricCells({ metric }: { metric: OperatorSpendMetric | null }) {
  const cell = (format: (value: OperatorSpendMetric) => string) => (metric ? format(metric) : "—")
  return (
    <>
      <TableCell className={numericCellClassName}>{cell((value) => formatUsd(value.spend_usd))}</TableCell>
      <TableCell className={numericCellClassName}>{cell((value) => formatCompact(value.input_tokens))}</TableCell>
      <TableCell className={numericCellClassName}>{cell((value) => formatCompact(value.output_tokens))}</TableCell>
      <TableCell className={numericCellClassName}>{cell((value) => formatCount(value.calls))}</TableCell>
      <TableCell className={numericCellClassName}>{cell((value) => formatCount(value.unpriced_calls))}</TableCell>
    </>
  )
}

// Fixed widths, so the five number columns share their positions in both tables.
function MetricHeads() {
  return (
    <>
      <TableHead className="w-[10%] text-right">Spend</TableHead>
      <TableHead className="w-[11.5%] text-right">Input tokens</TableHead>
      <TableHead className="w-[12%] text-right">Output tokens</TableHead>
      <TableHead className="w-[9%] text-right">Calls</TableHead>
      <TableHead className="w-[9%] text-right">Unpriced</TableHead>
    </>
  )
}

function ModelTable({ models }: { models: OperatorSpendResponse["by_model"] }) {
  return (
    <Table className={cn(portalTableClassName, portalFixedTableClassName)}>
      <TableHeader>
        <TableRow>
          <TableHead>Model</TableHead>
          <MetricHeads />
        </TableRow>
      </TableHeader>
      <TableBody>
        {models.length === 0 ? (
          <TableRow>
            <TableCell colSpan={6} data-empty="">
              —
            </TableCell>
          </TableRow>
        ) : (
          models.map((model) => (
            <TableRow key={model.model_id ?? "unknown-model"}>
              <TableCell>
                {model.model_id === null ? (
                  <span className="text-[var(--color-body)]">? Unknown model</span>
                ) : (
                  <span className="font-mono text-portal-small [overflow-wrap:anywhere]">{model.model_id}</span>
                )}
              </TableCell>
              <MetricCells metric={model} />
            </TableRow>
          ))
        )}
      </TableBody>
    </Table>
  )
}

function OrganizationTable({ organizations }: { organizations: OperatorSpendResponse["by_organization"] }) {
  return (
    <Table className={cn(portalTableClassName, portalFixedTableClassName)}>
      <TableHeader>
        <TableRow>
          <TableHead className="w-[19%]">Organization</TableHead>
          <TableHead>Status</TableHead>
          <MetricHeads />
        </TableRow>
      </TableHeader>
      <TableBody>
        {organizations.length === 0 ? (
          <TableRow>
            <TableCell colSpan={7} data-empty="">
              —
            </TableCell>
          </TableRow>
        ) : (
          organizations.map((organization) => (
            <TableRow key={organization.organization_id}>
              <TableCell className="[&_span]:whitespace-normal">
                <span className="block font-medium text-[var(--color-heading)]">{organization.name}</span>
                <SubLine>{organization.slug}</SubLine>
              </TableCell>
              <TableCell>
                <span className="flex items-center gap-3">
                  <StatusBadge display={describeOperatorTenantStatus(organization.status)} size="portal" />
                  {organization.error ? (
                    // Same code-then-detail treatment as the Organizations list read failure.
                    <span className="flex min-w-0 flex-col">
                      <span className="font-mono text-portal-micro text-[var(--color-label)]">{organization.error.code}</span>
                      <span className="text-portal-micro text-[var(--color-body)]">{organization.error.detail}</span>
                    </span>
                  ) : null}
                </span>
              </TableCell>
              <MetricCells metric={organization.metric} />
            </TableRow>
          ))
        )}
      </TableBody>
    </Table>
  )
}

function UsageBody({
  usage,
  metric,
  onMetricChange,
}: {
  usage: OperatorSpendResponse
  metric: UsageMetric
  onMetricChange: (metric: UsageMetric) => void
}) {
  const spec = USAGE_METRICS[metric]
  // Only the categories present in the period, in API order.
  const categories = usage.categories
  const byCategory = new Map(usage.by_category.map((entry) => [entry.category, entry]))

  return (
    <>
      <div className="flex flex-col gap-[22px]">
        <div>
          <div className="text-portal-label text-[var(--color-body)] uppercase">{spec.hero}</div>
          <div className="mt-2 text-portal-hero tabular-nums text-[var(--color-heading)] max-[760px]:text-[52px]">
            {spec.format(usage.total)}
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2.5">
          <ul aria-label="Categories" className="m-0 flex list-none flex-wrap gap-x-5 gap-y-1.5 p-0 text-portal-small text-[var(--color-body)]">
            {categories.map((category) => (
              <li key={category} className="inline-flex items-center gap-2">
                <Swatch category={category} />
                {categoryLabel(category)}
              </li>
            ))}
          </ul>
          <SegmentedControl label="Metric" options={METRIC_OPTIONS} value={metric} onValueChange={onMetricChange} small />
        </div>
        <Suspense fallback={<ChartFallback className="h-[316px] max-[760px]:h-[200px]" />}>
          <DailyUsageChart days={usage.daily} categories={categories} metric={metric} total={usage.total} />
        </Suspense>
        <UsageStats total={usage.total} />
      </div>

      <PortalSection labelledBy="usage-categories">
        <SectionTitle id="usage-categories">By category</SectionTitle>
        <RuledBlock>
          <div className="grid grid-cols-6 gap-x-8 gap-y-9 pt-[18px] max-[1100px]:grid-cols-2 max-[760px]:grid-cols-1">
            {categories.map((category, index) => (
              <div
                key={category}
                className={cn(
                  "min-w-0",
                  // Two charts fill the first row when the last row of three would have an empty cell.
                  index < 2 && categories.length % 3 === 2 ? "min-[1101px]:col-span-3" : "min-[1101px]:col-span-2",
                )}
              >
                <div className="flex items-center gap-2 text-portal-small text-[var(--color-label)]">
                  <Swatch category={category} />
                  {categoryLabel(category)}
                </div>
                <div className="mt-1.5 mb-1 flex items-baseline gap-2.5 tabular-nums">
                  <span className="text-portal-stat text-[var(--color-heading)]">
                    {spec.format(byCategory.get(category) ?? ZERO_METRIC)}
                  </span>
                  <span className="text-portal-small text-[var(--color-body)]">
                    {formatPercent(spec.value(byCategory.get(category) ?? ZERO_METRIC), spec.value(usage.total))}
                  </span>
                </div>
                <Suspense fallback={<ChartFallback className="h-[148px]" />}>
                  <CategoryUsageChart days={usage.daily} category={category} metric={metric} />
                </Suspense>
              </div>
            ))}
          </div>
        </RuledBlock>
      </PortalSection>

      <PortalSection labelledBy="usage-models">
        <SectionTitle id="usage-models">By model</SectionTitle>
        <RuledBlock>
          <ModelTable models={usage.by_model} />
        </RuledBlock>
      </PortalSection>

      <PortalSection labelledBy="usage-organizations">
        <SectionTitle id="usage-organizations">By organization</SectionTitle>
        <RuledBlock>
          <OrganizationTable organizations={usage.by_organization} />
        </RuledBlock>
      </PortalSection>
    </>
  )
}

export function OpsUsage({ session }: { session: ActiveOperatorSession }) {
  const searchParams = useSearchParams()
  const days = periodFrom(searchParams.get("days"))
  const [metric, setMetric] = useState<UsageMetric>("spend")
  const usage = useOperatorQuery(session, ["spend", days], (signal) => fetchOperatorSpend(session.token, days, signal), {
    keepPrevious: true,
  })

  function onPeriodChange(next: string) {
    const params = new URLSearchParams(searchParams.toString())
    params.set("days", next)
    // Next.js syncs native history updates into useSearchParams, without a server round trip.
    window.history.replaceState(null, "", `?${params.toString()}`)
  }

  return (
    <PortalPage>
      <PageHead>
        <div className="flex min-w-0 flex-col gap-1.5">
          <PageTitle>Usage</PageTitle>
          {usage.data ? (
            <span className="text-[18px] tabular-nums text-[var(--color-body)]">
              {formatDay(usage.data.period.from_date)} to {formatDay(usage.data.period.to_date)}
            </span>
          ) : null}
        </div>
        <div className="flex items-center gap-2.5">
          {/* Also covers a cached period that refetches on return. */}
          {usage.isFetching && usage.data ? <Spinner aria-label="Loading usage" className="size-4" /> : null}
          <SegmentedControl label="Period" options={PERIOD_OPTIONS} value={String(days)} onValueChange={onPeriodChange} />
        </div>
      </PageHead>
      {usage.isPending ? (
        <OperatorLoading label="Loading usage" />
      ) : usage.isError ? (
        // OperatorReadError's alert without its page wrapper, so the period control stays usable.
        <Alert className="max-w-xl">
          <AlertTitle>Couldn&apos;t load usage</AlertTitle>
          <AlertDescription className="flex flex-col items-start gap-3">
            {operatorErrorMessage(usage.error)}
            <Button variant="neutral" size="portal-sm" onClick={() => void usage.refetch()}>
              Try again
            </Button>
          </AlertDescription>
        </Alert>
      ) : (
        <UsageBody usage={usage.data} metric={metric} onMetricChange={setMetric} />
      )}
    </PortalPage>
  )
}
