"use client"

import { DecisionMarker } from "@/components/portal/decision-marker"
import type { DashboardGroup, DashboardRange, DashboardScenarioOption } from "@/components/portal/dashboard-types"
import { PageHead, PageTitle } from "@/components/portal/portal-page"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from "@/components/ui/select"

const RANGE_OPTIONS = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
] as const

export interface DashboardHeaderProps {
  /** Scenarios present in this org's uploads. */
  scenarios: DashboardScenarioOption[]
  group: DashboardGroup
  onGroupChange: (group: DashboardGroup) => void
  range: DashboardRange
  onRangeChange: (range: DashboardRange) => void
  /** Range bounds as axis labels, e.g. "Sep 1" and "Sep 30". */
  from: string
  to: string
  /** The one scenario behind "All employees", or null when there are several. */
  scenarioName: string | null
}

export function DashboardHeader({
  scenarios,
  group,
  onGroupChange,
  range,
  onRangeChange,
  from,
  to,
  scenarioName,
}: DashboardHeaderProps) {
  const items = [{ value: "all", label: "All employees" }, ...scenarios.map((s) => ({ value: s.id, label: s.name }))]
  const prefix = group === "all" && scenarioName ? `${scenarioName} · ` : ""

  return (
    <PageHead>
      <div className="flex min-w-0 flex-col gap-1.5">
        <PageTitle>Dashboard</PageTitle>
        <span className="text-[18px] tabular-nums text-[var(--color-body)]">
          {prefix}
          {from} to {to}
        </span>
      </div>
      <div className="flex min-w-0 flex-wrap items-center gap-2.5">
        <span className="inline-flex items-center">
          <Select
            items={items}
            value={group}
            onValueChange={(value) => {
              if (value) onGroupChange(value)
            }}
          >
            <SelectTrigger
              aria-label="Group"
              size="portal"
              className="max-w-full text-portal-body data-[size=portal]:h-[38px]"
            >
              <SelectValue />
            </SelectTrigger>
            <SelectContent alignItemWithTrigger={false} align="start">
              <SelectItem value="all">All employees</SelectItem>
              <SelectGroup>
                <SelectLabel>Scenario</SelectLabel>
                {scenarios.map((scenario) => (
                  <SelectItem key={scenario.id} value={scenario.id}>
                    {scenario.name}
                  </SelectItem>
                ))}
              </SelectGroup>
            </SelectContent>
          </Select>
          <DecisionMarker tip="Open: whether employers can filter the dashboard by upload batch." />
        </span>
        <span className="inline-flex items-center">
          <SegmentedControl
            label="Date range"
            options={RANGE_OPTIONS}
            value={String(range) as (typeof RANGE_OPTIONS)[number]["value"]}
            onValueChange={(value) => onRangeChange(Number(value) as DashboardRange)}
          />
          <DecisionMarker tip="Open: which numbers the range filters. Shown: completed, entered, chart and weeks; invited, rate and status use all time." />
        </span>
      </div>
    </PageHead>
  )
}
