"use client"

import Link from "next/link"
import { type ReactNode } from "react"
import { CheckIcon } from "lucide-react"

import type { ScenarioPublishState } from "@/components/operator/scenario-picker"
import { DecisionMarker } from "@/components/portal/decision-marker"
import { DECISION } from "@/components/portal/decisions"
import {
  formatCount,
  formatMinutes,
  numericCellClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import {
  BackLink,
  DefinitionList,
  MutedCell,
  NameLink,
  PageHead,
  PageHeadGroup,
  PageTitle,
  PortalPage,
  PortalSection,
  RuledBlock,
  SectionHead,
  SectionTitle,
  SubLine,
} from "@/components/portal/portal-page"
import { buttonVariants } from "@/components/ui/button-variants"
import { StatusBadge } from "@/components/ui/status-badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { describeScenarioStatus } from "@/lib/aiw/status-display"
import { dimensionLabel } from "@/lib/dimension-labels"
import { cn } from "@/lib/utils"

export interface ScenarioSummary {
  id: string
  /** Readable "Scenario ID" (manifest folder); null until the scenario is registered. */
  scenarioId: string | null
  name: string
  href: string
  /** Time limit of each task; null when a task has none. */
  taskMinutes: (number | null)[]
  /** Sum of the task limits; null when any task has none. */
  minutes: number | null
  status: ScenarioPublishState
  /** False until the operator registers it (Scenario ID and availability). */
  registered: boolean
  /** "All organizations" or the one organization it is restricted to. */
  availableTo: string
  /** Each task's scored dimension keys: the scored skills, and Adaptive Flexibility where it is scored. */
  taskDimensions: string[][]
  /** Steps scoring: no Adaptive Flexibility score. */
  noAfScore: boolean
  /** Open decision about this scenario's publish state, shown as a `?`. */
  statusDecision?: string
}

function ScenarioStatus({ scenario }: { scenario: ScenarioSummary }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      <StatusBadge display={describeScenarioStatus(scenario.status)} size="portal" />
      {scenario.registered ? null : <StatusBadge display={describeScenarioStatus("not_registered")} size="portal" />}
      {scenario.statusDecision ? <DecisionMarker tip={scenario.statusDecision} /> : null}
    </span>
  )
}

const SKILLS = ["delegation", "description", "discernment", "diligence"] as const
const ADAPTIVE_FLEXIBILITY = "adaptive_flexibility"

/** The scored skills in framework order: all four, or the subset a scenario scores. */
function scoredSkills(scenario: ScenarioSummary): string[] {
  return SKILLS.filter((skill) => scenario.taskDimensions.some((dimensions) => dimensions.includes(skill)))
}

function DimensionsText({ scenario }: { scenario: ScenarioSummary }) {
  const skills = scoredSkills(scenario)
  // A draft without a scoring unit measures nothing, so it names no Adaptive Flexibility either.
  if (skills.length === 0) return <NotMeasured />
  const skillsText = skills.length === SKILLS.length ? "4D" : skills.map(dimensionLabel).join(" · ")
  if (scenario.taskMinutes.length === 1) return <>{skillsText}</>
  if (scenario.noAfScore) {
    return (
      <>
        {skillsText} ·{" "}
        <MutedCell>
          Adaptive
          <DecisionMarker tip={DECISION.afNoScore} />
        </MutedCell>
      </>
    )
  }
  if (scenario.taskDimensions.some((dimensions) => dimensions.includes(ADAPTIVE_FLEXIBILITY))) {
    return <>{skillsText} · Adaptive</>
  }
  return <>{skillsText}</>
}

export interface ScenarioLibraryRow extends ScenarioSummary {
  organizationNames: string[]
}

/** Operator "Scenarios" library page body. */
export function ScenarioLibrary({ scenarios }: { scenarios: ScenarioLibraryRow[] }) {
  const numeric = numericCellClassName
  return (
    <PortalPage>
      <PageHead>
        <PageHeadGroup>
          <PageTitle>Scenarios</PageTitle>
        </PageHeadGroup>
      </PageHead>
      <RuledBlock>
        <Table className={cn(portalTableClassName, "min-w-[880px]")}>
          <TableHeader>
            <TableRow>
              <TableHead>
                Scenario
                <DecisionMarker tip="Open: display names. Recovery Day and Recovery Day v3 are working names; the manifest name is “Using data to plan an all-day staff event”." />
              </TableHead>
              <TableHead className="text-right">Tasks</TableHead>
              <TableHead className="text-right">
                Length
                <DecisionMarker tip="Open: length adds up the time limit of each task. Draft variants estimate 20–45 min per task." />
              </TableHead>
              <TableHead>Dimensions</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Available to</TableHead>
              <TableHead>Organizations</TableHead>
              <TableHead className="text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {scenarios.map((scenario) => (
              <TableRow key={scenario.id}>
                <TableCell>
                  <NameLink href={scenario.href}>{scenario.name}</NameLink>
                  <SubLine>{scenario.scenarioId ?? "—"}</SubLine>
                </TableCell>
                <TableCell className={numeric}>{scenario.taskMinutes.length}</TableCell>
                <TableCell className={numeric}>{formatMinutes(scenario.minutes)}</TableCell>
                <TableCell className="whitespace-nowrap!">
                  <DimensionsText scenario={scenario} />
                </TableCell>
                <TableCell>
                  <ScenarioStatus scenario={scenario} />
                </TableCell>
                <TableCell>{scenario.availableTo}</TableCell>
                <TableCell>
                  {scenario.organizationNames.length ? (
                    scenario.organizationNames.join(", ")
                  ) : (
                    <span className="text-[var(--color-body)]">—</span>
                  )}
                </TableCell>
                <TableCell className="text-right">
                  <Link href={scenario.href} className={cn(buttonVariants({ variant: "neutral", size: "portal-sm" }))}>
                    Open
                  </Link>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </RuledBlock>
    </PortalPage>
  )
}

export interface ScenarioOrganizationRow {
  id: string
  name: string
  host: string
  href: string
  linksIssued: number
}

export interface ScenarioDetailProps {
  scenario: ScenarioSummary
  libraryHref: string
  organizations: ScenarioOrganizationRow[]
  /** Header actions: Preview as employee, and Retire for a published scenario. */
  actions: ReactNode
  /** The availability side panel (Scenario ID, Available to, Register). */
  panel: ReactNode
}

function Measured() {
  return (
    <span role="img" aria-label="Measured" className="inline-flex text-[var(--color-label)]">
      <CheckIcon aria-hidden="true" className="size-4" />
    </span>
  )
}

function NotMeasured() {
  return <span className="text-[var(--color-body)]">—</span>
}

/** Operator scenario detail: facts, tasks, measured dimensions, organizations using it. */
export function ScenarioDetail({ scenario, libraryHref, organizations, actions, panel }: ScenarioDetailProps) {
  const numeric = numericCellClassName
  const twoTasks = scenario.taskMinutes.length > 1
  const skills = scoredSkills(scenario)

  return (
    <PortalPage>
      <div className="flex flex-col gap-3.5">
        <BackLink href={libraryHref}>Scenarios</BackLink>
        <PageHead>
          <PageHeadGroup>
            <PageTitle>{scenario.name}</PageTitle>
          </PageHeadGroup>
          <div className="flex flex-wrap items-center gap-2">{actions}</div>
        </PageHead>
      </div>
      <div className="grid grid-cols-[minmax(0,1.6fr)_minmax(220px,1fr)] items-start gap-[22px] max-[1100px]:grid-cols-1">
        <RuledBlock padded>
          <DefinitionList
            items={[
              { term: "Tasks", detail: scenario.taskMinutes.length },
              { term: "Length", detail: formatMinutes(scenario.minutes) },
              { term: "Status", detail: <ScenarioStatus scenario={scenario} /> },
            ]}
          />
        </RuledBlock>
        {panel}
      </div>
      <PortalSection labelledBy="tasks-heading">
        <SectionHead>
          <SectionTitle id="tasks-heading">Tasks</SectionTitle>
        </SectionHead>
        <RuledBlock>
          <Table className={portalTableClassName}>
            <TableHeader>
              <TableRow>
                <TableHead>Task</TableHead>
                <TableHead className="text-right">Length</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {scenario.taskMinutes.map((minutes, index) => (
                // A task's identity is its position (Task 1, Task 2); the list never reorders.
                // react-doctor-disable-next-line react-doctor/no-array-index-as-key
                <TableRow key={index}>
                  <TableCell>Task {index + 1}</TableCell>
                  <TableCell className={numeric}>{formatMinutes(minutes)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </RuledBlock>
      </PortalSection>
      <PortalSection labelledBy="dimensions-heading">
        <SectionHead>
          <SectionTitle id="dimensions-heading">Measured dimensions</SectionTitle>
        </SectionHead>
        <RuledBlock>
          <Table className={portalTableClassName}>
            <TableHeader>
              <TableRow>
                <TableHead>Dimension</TableHead>
                <TableHead>Task 1</TableHead>
                {twoTasks ? <TableHead>Task 2</TableHead> : null}
              </TableRow>
            </TableHeader>
            <TableBody>
              {skills.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={twoTasks ? 3 : 2} data-empty="">
                    —
                  </TableCell>
                </TableRow>
              ) : null}
              {skills.map((skill) => (
                <TableRow key={skill}>
                  <TableCell>{dimensionLabel(skill)}</TableCell>
                  {scenario.taskDimensions.map((dimensions, index) => (
                    // A task's identity is its position (Task 1, Task 2); the list never reorders.
                    // react-doctor-disable-next-line react-doctor/no-array-index-as-key
                    <TableCell key={index}>{dimensions.includes(skill) ? <Measured /> : <NotMeasured />}</TableCell>
                  ))}
                </TableRow>
              ))}
              {twoTasks && skills.length > 0 ? (
                <TableRow>
                  <TableCell>Adaptive Flexibility</TableCell>
                  <TableCell>
                    <NotMeasured />
                  </TableCell>
                  <TableCell>
                    {scenario.noAfScore ? (
                      <MutedCell>
                        —
                        <DecisionMarker tip={DECISION.afNoScore} />
                      </MutedCell>
                    ) : scenario.taskDimensions[1]?.includes(ADAPTIVE_FLEXIBILITY) ? (
                      <Measured />
                    ) : (
                      <NotMeasured />
                    )}
                  </TableCell>
                </TableRow>
              ) : null}
            </TableBody>
          </Table>
        </RuledBlock>
      </PortalSection>
      <PortalSection labelledBy="orgs-using-heading">
        <SectionHead>
          <SectionTitle id="orgs-using-heading">Organizations using it</SectionTitle>
        </SectionHead>
        <RuledBlock>
          <Table className={portalTableClassName}>
            <TableHeader>
              <TableRow>
                <TableHead>Organization</TableHead>
                <TableHead className="text-right">Links issued</TableHead>
                <TableHead className="text-right">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {organizations.length === 0 ? (
                <TableRow>
                  <TableCell colSpan={3} data-empty="">
                    No organizations
                  </TableCell>
                </TableRow>
              ) : (
                organizations.map((org) => (
                  <TableRow key={org.id}>
                    <TableCell>
                      <NameLink href={org.href}>{org.name}</NameLink>
                      <SubLine>{org.host}</SubLine>
                    </TableCell>
                    <TableCell className={numeric}>{formatCount(org.linksIssued)}</TableCell>
                    <TableCell className="text-right">
                      <Link href={org.href} className={cn(buttonVariants({ variant: "neutral", size: "portal-sm" }))}>
                        Open
                      </Link>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        </RuledBlock>
      </PortalSection>
    </PortalPage>
  )
}
