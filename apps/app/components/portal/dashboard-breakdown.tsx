"use client"

import { useState, type ReactNode } from "react"
import { LayersIcon } from "lucide-react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { DECISION } from "@/components/portal/decisions"
import type {
  DashboardBands,
  DashboardBandTask,
  DashboardStatus,
  DimensionBreakdown,
  Hideable,
  WeekBreakdownRow,
  WeekCell,
} from "@/components/portal/dashboard-types"
import {
  dateCellClassName,
  formatCount,
  formatScore,
  numericCellClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import {
  HiddenCell,
  PortalSection,
  RuledBlock,
  ScoreChange,
  SectionHead,
  SectionTitle,
} from "@/components/portal/portal-page"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { BandBreakdown, type BandBreakdownRow } from "@/components/employer/band-breakdown"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { cn } from "@/lib/utils"

type BreakdownView = "dimension" | "week"

const VIEW_OPTIONS = [
  { value: "dimension", label: "dimension" },
  { value: "week", label: "week" },
] as const

/** Dashed panel shown where scores need one scenario. */
export function SelectScenarioPanel({ scenarioNames }: { scenarioNames: string[] }) {
  return (
    <div
      role="status"
      className="mt-2 flex flex-col items-start gap-1.5 rounded-[var(--radius-card)] border border-dashed border-[var(--color-border-strong)] bg-[var(--color-surface-subtle)] px-[22px] py-7"
    >
      <span className="flex items-center gap-2 font-medium text-[var(--color-heading)]">
        <LayersIcon aria-hidden="true" className="size-4" />
        Select a scenario
        <DecisionMarker tip={DECISION.mixed} />
      </span>
      <span className="text-portal-small tabular-nums text-[var(--color-body)]">{scenarioNames.join(" · ")}</span>
    </div>
  )
}

function Score({ value }: { value: Hideable }) {
  return value === "hidden" ? <HiddenCell /> : <>{formatScore(value)}</>
}

function Change({ value }: { value: Hideable }) {
  return value === "hidden" ? <HiddenCell /> : <ScoreChange value={value} />
}

function WeekValue({ value, render }: { value: WeekCell; render: (value: number) => ReactNode }) {
  if (value === null) return <>—</>
  if (value === "hidden") return <HiddenCell />
  return <>{render(value)}</>
}

const ADAPTIVE_FLEXIBILITY = "Adaptive Flexibility"

// A one-task scenario: one Score column, no Adaptive Flexibility row (L570, L576).
function OneTaskDimensionTable({ breakdown }: { breakdown: Extract<DimensionBreakdown, { kind: "one_task" }> }) {
  return (
    <Table className={portalTableClassName}>
      <TableHeader>
        <TableRow>
          <TableHead>Dimension</TableHead>
          <TableHead className="text-right">Score</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {breakdown.rows.map((row) => (
          <TableRow key={row.name}>
            <TableCell>{row.name}</TableCell>
            <TableCell className={numericCellClassName}>
              <Score value={row.score} />
            </TableCell>
          </TableRow>
        ))}
        <TableRow data-total="">
          <TableCell>
            <span className="inline-flex items-center">
              People scored
              <DecisionMarker tip={DECISION.small} />
            </span>
          </TableCell>
          <TableCell className={numericCellClassName}>{formatCount(breakdown.peopleScored)}</TableCell>
        </TableRow>
      </TableBody>
    </Table>
  )
}

function DimensionTable({ breakdown }: { breakdown: Extract<DimensionBreakdown, { kind: "single" }> }) {
  const af = breakdown.adaptiveFlexibility
  const numeric = numericCellClassName
  const dash = cn(numeric, "text-[var(--color-body)]")
  return (
    <Table className={portalTableClassName}>
      <TableHeader>
        <TableRow>
          <TableHead>Dimension</TableHead>
          <TableHead className="text-right">Task 1</TableHead>
          <TableHead className="text-right">Task 2</TableHead>
          <TableHead className="text-right">
            Change
            <DecisionMarker tip={DECISION.change} />
          </TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {breakdown.rows.map((row) => (
          <TableRow key={row.name}>
            <TableCell>{row.name}</TableCell>
            <TableCell className={numeric}>
              <Score value={row.task1} />
            </TableCell>
            <TableCell className={numeric}>
              <Score value={row.task2} />
            </TableCell>
            <TableCell className={numeric}>
              <Change value={row.change} />
            </TableCell>
          </TableRow>
        ))}
        <TableRow>
          <TableCell>
            <span className="inline-flex items-center">
              {ADAPTIVE_FLEXIBILITY}
              {af.kind === "no_score" ? <DecisionMarker tip={DECISION.afNoScore} /> : null}
            </span>
          </TableCell>
          <TableCell className={dash}>—</TableCell>
          {af.kind === "no_score" ? (
            <TableCell className={dash}>—</TableCell>
          ) : (
            <TableCell className={numeric}>
              <Score value={af.task2} />
            </TableCell>
          )}
          <TableCell className={dash}>—</TableCell>
        </TableRow>
        <TableRow data-total="">
          <TableCell>
            <span className="inline-flex items-center">
              People scored
              <DecisionMarker tip={DECISION.small} />
            </span>
          </TableCell>
          <TableCell className={numeric}>{formatCount(breakdown.peopleScored.task1)}</TableCell>
          <TableCell className={numeric}>{formatCount(breakdown.peopleScored.task2)}</TableCell>
          <TableCell className={numeric}>{formatCount(breakdown.peopleScored.both)}</TableCell>
        </TableRow>
      </TableBody>
    </Table>
  )
}

// Mixed scenarios: scores need one scenario, so the score columns show "—".
// A one-task scenario has one Score column and no Task 2 or Change.
function WeekTable({ weeks, kind }: { weeks: WeekBreakdownRow[]; kind: DimensionBreakdown["kind"] }) {
  const numeric = numericCellClassName
  const mixed = kind === "mixed"
  const oneTask = kind === "one_task"
  return (
    <Table className={cn(portalTableClassName, "min-w-[600px]")}>
      <TableHeader>
        <TableRow>
          <TableHead>Week</TableHead>
          <TableHead className="text-right">Entered</TableHead>
          <TableHead className="text-right">Completed</TableHead>
          <TableHead className="text-right">{oneTask ? "Score" : "Task 1"}</TableHead>
          {oneTask ? null : <TableHead className="text-right">Task 2</TableHead>}
          {oneTask ? null : <TableHead className="text-right">Change</TableHead>}
          <TableHead className="text-right">Median time</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {weeks.map((week) => (
          <TableRow key={week.label}>
            <TableCell className={dateCellClassName}>{week.label}</TableCell>
            <TableCell className={numeric}>{week.entered}</TableCell>
            <TableCell className={numeric}>{week.completed}</TableCell>
            <TableCell className={numeric}>
              <WeekValue value={mixed ? null : week.task1} render={formatScore} />
            </TableCell>
            {oneTask ? null : (
              <TableCell className={numeric}>
                <WeekValue value={mixed ? null : week.task2} render={formatScore} />
              </TableCell>
            )}
            {oneTask ? null : (
              <TableCell className={numeric}>
                <WeekValue value={mixed ? null : week.change} render={(value) => <ScoreChange value={value} />} />
              </TableCell>
            )}
            <TableCell className={numeric}>
              <WeekValue value={week.medianMinutes} render={(value) => `${value} min`} />
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

export interface DashboardBreakdownProps {
  byDimension: DimensionBreakdown
  byWeek: WeekBreakdownRow[]
}

/** "Breakdown" by dimension (Task 1 / Task 2 / Change) or by week. */
export function DashboardBreakdown({ byDimension, byWeek }: DashboardBreakdownProps) {
  const [view, setView] = useState<BreakdownView>("dimension")

  let body: ReactNode
  if (view === "week") body = <WeekTable weeks={byWeek} kind={byDimension.kind} />
  else if (byDimension.kind === "mixed") body = <SelectScenarioPanel scenarioNames={byDimension.scenarioNames} />
  else if (byDimension.kind === "one_task") body = <OneTaskDimensionTable breakdown={byDimension} />
  else body = <DimensionTable breakdown={byDimension} />

  return (
    <PortalSection labelledBy="breakdown-heading">
      <SectionHead>
        <SectionTitle id="breakdown-heading">
          Breakdown
          <DecisionMarker tip="Open: one decimal (shown) or whole numbers." />
        </SectionTitle>
        <SegmentedControl label="Breakdown by" options={VIEW_OPTIONS} value={view} onValueChange={setView} small />
      </SectionHead>
      {body}
    </PortalSection>
  )
}

function bandRow(label: "Task 1" | "Task 2", task: DashboardBandTask, minGroupSize: number): BandBreakdownRow {
  const size = formatCount(task.eligible)
  if (task.counts) return { label, size, counts: task.counts }
  return {
    label,
    size,
    counts: null,
    hidden: (
      <span className="inline-flex items-center gap-1 text-portal-small">
        <HiddenCell />
        <span className="tabular-nums text-[var(--color-body)]">{` · ${task.eligible} of ${minGroupSize} with ${label}`}</span>
      </span>
    ),
  }
}

/** Deliverable Quality band counts per task, one stacked bar each. */
export function DashboardBandSection({
  bands,
  minGroupSize,
}: {
  bands: NonNullable<DashboardBands>
  minGroupSize: number
}) {
  return (
    <PortalSection labelledBy="bands-heading">
      <RuledBlock padded>
        <SectionTitle id="bands-heading">Deliverable Quality by band</SectionTitle>
      </RuledBlock>
      <BandBreakdown
        rows={[
          bandRow("Task 1", bands.task1, minGroupSize),
          ...(bands.task2 ? [bandRow("Task 2", bands.task2, minGroupSize)] : []),
        ]}
      />
    </PortalSection>
  )
}

/** Status key-value list; counts are all time. */
export function DashboardStatusList({ status }: { status: DashboardStatus }) {
  const rows = [
    { label: "Not started", value: status.notStarted },
    { label: "In progress", value: status.inProgress },
    { label: "Completed", value: status.completed },
    { label: "Links issued", value: status.linksIssued },
  ]
  return (
    <PortalSection labelledBy="status-heading">
      <SectionHead className="min-h-[30px]">
        <SectionTitle id="status-heading">Status</SectionTitle>
      </SectionHead>
      <dl className="m-0 flex flex-col">
        {rows.map((row) => (
          <div key={row.label} className="flex justify-between gap-3 border-b border-[var(--color-border-default)] py-3">
            <dt className="text-[var(--color-label)]">{row.label}</dt>
            <dd className="m-0 tabular-nums text-[var(--color-heading)]">{formatCount(row.value)}</dd>
          </div>
        ))}
      </dl>
    </PortalSection>
  )
}
