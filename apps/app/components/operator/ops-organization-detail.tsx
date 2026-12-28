"use client"

import { useState } from "react"
import Link from "next/link"
import { DatabaseIcon, DownloadIcon, EyeIcon, PencilIcon, PlusIcon, UploadIcon } from "lucide-react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import {
  dateCellClassName,
  formatCount,
  formatMinutes,
  numericCellClassName,
  portalEvenRowsClassName,
  portalFixedTableClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import {
  BackLink,
  DefinitionList,
  EmailText,
  NameLink,
  PageHead,
  PageHeadGroup,
  PageTitle,
  PortalSection,
  RuledBlock,
  SectionHead,
  SectionTitle,
} from "@/components/portal/portal-page"
import { FieldError, PendingButton } from "@/components/portal/portal-form"
import { StaffTable, type StaffTableProps } from "@/components/portal/staff-table"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { Spinner } from "@/components/ui/spinner"
import { StatusBadge } from "@/components/ui/status-badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { describeOrganizationStatus } from "@/lib/aiw/status-display"
import { cn } from "@/lib/utils"

export interface OrgDetailHeaderProps {
  name: string
  organizationsHref: string
  host: string
  /** Null for an organization without an allowed domain (SSO). */
  emailDomain: string | null
  /** Formatted creation date. */
  created: string
  /** Raw organization status from the API; null when the read did not return it. */
  status: string | null
  /** The legacy activity and run exports page. */
  researchHref: string
  /** Absent when the organization read returned no status, so there is nothing to edit against. */
  onEdit?: () => void
  onEnter: () => void
  entering?: boolean
}

/** Back link, org name and status with "Edit organization" and "Enter org", and the Host / domain / Created list. */
export function OrgDetailHeader({
  name,
  organizationsHref,
  host,
  emailDomain,
  created,
  status,
  researchHref,
  onEdit,
  onEnter,
  entering = false,
}: OrgDetailHeaderProps) {
  return (
    <>
      <div className="flex flex-col gap-3.5">
        <BackLink href={organizationsHref}>Organizations</BackLink>
        <PageHead>
          <PageHeadGroup>
            <PageTitle>{name}</PageTitle>
            {status === null ? null : <StatusBadge display={describeOrganizationStatus(status)} size="portal" />}
          </PageHeadGroup>
          <div className="flex flex-wrap items-center gap-2">
            <Link href={researchHref} className={cn(buttonVariants({ variant: "neutral", size: "portal" }))}>
              <DatabaseIcon aria-hidden="true" />
              Research data
            </Link>
            {onEdit ? (
              <Button type="button" variant="ghost" size="portal" onClick={onEdit}>
                <PencilIcon aria-hidden="true" />
                Edit organization
              </Button>
            ) : null}
            <PendingButton type="button" variant="primary" size="portal" pending={entering} onClick={onEnter}>
              {entering ? null : <EyeIcon aria-hidden="true" />}
              Enter org
            </PendingButton>
          </div>
        </PageHead>
      </div>
      <RuledBlock padded>
        <DefinitionList
          className="min-[1101px]:grid-cols-[36fr_28fr_36fr] min-[1101px]:gap-x-0 min-[1101px]:[&>div+div]:pl-4"
          items={[
            { term: "Host", detail: host, mono: true },
            { term: "Allowed email domain", detail: emailDomain ? `@${emailDomain}` : "—", mono: true },
            { term: "Created", detail: created },
          ]}
        />
      </RuledBlock>
    </>
  )
}

// Windows can give a CSV an Excel type, so the name counts too.
function isCsv(file: File): boolean {
  return file.type === "text/csv" || /\.csv$/i.test(file.name)
}

// Stable empty default for the per-row pending sets.
const NONE: ReadonlySet<string> = new Set()

export interface AssignedScenarioRow {
  id: string
  name: string
  href: string
  /** Run arm label, e.g. "Fixed · AI feedback" or "Randomized". */
  arm: string
  taskCount: number
  /** Null when the scenario has no time limit. */
  minutes: number | null
  linksIssued: number
}

export interface AssignedScenariosSectionProps {
  scenarios: AssignedScenarioRow[]
  onAdd: () => void
  onRemove: (scenarioId: string) => void
  /** Scenarios whose removal is running. */
  removingScenarioIds?: ReadonlySet<string>
}

export function AssignedScenariosSection({
  scenarios,
  onAdd,
  onRemove,
  removingScenarioIds = NONE,
}: AssignedScenariosSectionProps) {
  const numeric = numericCellClassName
  return (
    <PortalSection labelledBy="assigned-heading">
      <SectionHead>
        <SectionTitle id="assigned-heading">Assigned scenarios</SectionTitle>
        <Button variant="ghost" size="portal-sm" onClick={onAdd}>
          <PlusIcon aria-hidden="true" />
          Add scenario
        </Button>
      </SectionHead>
      <RuledBlock>
        <Table className={cn(portalTableClassName, portalFixedTableClassName, portalEvenRowsClassName)}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-[36%]">Scenario</TableHead>
              <TableHead>
                Arm
                <DecisionMarker tip="Open: whether the arm can change after links are issued. Shown: it cannot." />
              </TableHead>
              <TableHead className="w-[7%] text-right">Tasks</TableHead>
              <TableHead className="w-[10%] text-right">Length</TableHead>
              <TableHead className="w-[98px] text-right">Links issued</TableHead>
              <TableHead className="w-[168px] text-right">
                <DecisionMarker tip="Open: whether a scenario with issued links can be removed, and what happens to those links." />
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {scenarios.length === 0 ? (
              <TableRow>
                <TableCell colSpan={6} data-empty="">
                  No assigned scenarios
                </TableCell>
              </TableRow>
            ) : (
              scenarios.map((scenario) => (
                <TableRow key={scenario.id}>
                  <TableCell>
                    <NameLink href={scenario.href}>{scenario.name}</NameLink>
                  </TableCell>
                  <TableCell>{scenario.arm}</TableCell>
                  <TableCell className={numeric}>{scenario.taskCount}</TableCell>
                  <TableCell className={numeric}>{formatMinutes(scenario.minutes)}</TableCell>
                  <TableCell className={numeric}>{formatCount(scenario.linksIssued)}</TableCell>
                  <TableCell className="text-right">
                    <PendingButton
                      type="button"
                      variant="neutral"
                      size="portal-sm"
                      pending={removingScenarioIds.has(scenario.id)}
                      onClick={() => onRemove(scenario.id)}
                    >
                      Remove
                    </PendingButton>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </RuledBlock>
    </PortalSection>
  )
}

export interface UploadBatchRow {
  id: string
  fileName: string
  scenario: { name: string; href: string } | null
  /** Formatted upload date. */
  uploaded: string
  uploadedBy: string
  links: number
  skipped: number
}

export interface EmployeesSectionProps {
  /** Null for an organization without an allowed domain. */
  emailDomain: string | null
  batches: UploadBatchRow[]
  onUpload: () => void
  /** A CSV dropped on the section. */
  onFileDrop: (file: File) => void
  onDownloadLinks: (batchId: string) => void
  /** Batches whose links export is running. */
  downloadingBatchIds?: ReadonlySet<string>
}

/** Employees: upload zone and the upload batches table (with Scenario column). */
export function EmployeesSection({
  emailDomain,
  batches,
  onUpload,
  onFileDrop,
  onDownloadLinks,
  downloadingBatchIds = NONE,
}: EmployeesSectionProps) {
  const [dragging, setDragging] = useState(false)
  const [dropRefused, setDropRefused] = useState(false)
  const numeric = numericCellClassName

  return (
    // The whole section takes a dropped file; the dashed zone shows where a drop goes.
    <PortalSection
      labelledBy="employees-heading"
      onDragOver={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return
        event.preventDefault()
        setDragging(true)
        setDropRefused(false)
      }}
      onDragLeave={(event) => {
        // Moving between elements inside the section is not a leave.
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
      }}
      onDrop={(event) => {
        if (!event.dataTransfer.types.includes("Files")) return
        event.preventDefault()
        setDragging(false)
        const { files } = event.dataTransfer
        if (files.length === 1 && isCsv(files[0])) onFileDrop(files[0])
        else setDropRefused(true)
      }}
    >
      <SectionHead>
        <SectionTitle id="employees-heading">
          Employees
          <DecisionMarker tip="Open: who uploads the list, ops or the employer." />
        </SectionTitle>
        <div
          data-testid="upload-zone"
          className={cn(
            "rounded-[var(--radius-control)] border border-dashed",
            dragging
              ? "border-[var(--color-accent)] bg-[var(--ops-accent-soft)]"
              : "border-[var(--color-border-control)] bg-[var(--color-surface-card)]",
          )}
        >
          <Button variant="quiet" size="portal-sm" className="text-[var(--color-accent)]" onClick={() => { setDropRefused(false); onUpload() }}>
            <UploadIcon aria-hidden="true" />
            Upload CSV
          </Button>
        </div>
      </SectionHead>
      {dropRefused ? <FieldError alert>Drop one CSV file.</FieldError> : null}
      <RuledBlock>
        <Table className={cn(portalTableClassName, portalFixedTableClassName, portalEvenRowsClassName)}>
          <TableHeader>
            <TableRow>
              <TableHead className="w-[16%]">File</TableHead>
              <TableHead className="w-[20%]">Scenario</TableHead>
              <TableHead className="w-[114px]">Uploaded</TableHead>
              <TableHead>Uploaded by</TableHead>
              <TableHead className="w-[62px] text-right">Links</TableHead>
              <TableHead className="w-[98px] text-right">
                Skipped
                <DecisionMarker
                  tip={`Open: whether employee emails must match @${emailDomain ?? "—"} (skipped rows here are duplicates or other domains).`}
                />
              </TableHead>
              <TableHead className="w-[168px] text-right">
                <DecisionMarker tip="Open: whether a repeat download returns the same links or issues new ones that replace them." />
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {batches.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} data-empty="">
                  No uploads
                </TableCell>
              </TableRow>
            ) : (
              batches.map((batch) => (
                <TableRow key={batch.id}>
                  <TableCell className="font-mono text-[0.9em] font-medium text-[var(--color-heading)]">
                    {batch.fileName}
                  </TableCell>
                  <TableCell>
                    {batch.scenario ? (
                      <NameLink href={batch.scenario.href} quiet>
                        {batch.scenario.name}
                      </NameLink>
                    ) : (
                      "—"
                    )}
                  </TableCell>
                  <TableCell className={dateCellClassName}>{batch.uploaded}</TableCell>
                  <TableCell>
                    <EmailText email={batch.uploadedBy} />
                  </TableCell>
                  <TableCell className={numeric}>{formatCount(batch.links)}</TableCell>
                  <TableCell className={numeric}>{batch.skipped}</TableCell>
                  <TableCell className="text-right">
                    <Button
                      variant="neutral"
                      size="portal-sm"
                      disabled={downloadingBatchIds.has(batch.id)}
                      aria-busy={downloadingBatchIds.has(batch.id) || undefined}
                      onClick={() => onDownloadLinks(batch.id)}
                    >
                      {downloadingBatchIds.has(batch.id) ? <Spinner aria-hidden="true" /> : <DownloadIcon aria-hidden="true" />}
                      Download links
                    </Button>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </RuledBlock>
    </PortalSection>
  )
}

export type OrgStaffSectionProps = Omit<StaffTableProps, "readOnly" | "showRoleDecision" | "sharedColumns"> & {
  onOpenAdd: () => void
}

/** Staff section of the ops org detail page. */
export function OrgStaffSection({ onOpenAdd, ...table }: OrgStaffSectionProps) {
  return (
    <PortalSection labelledBy="staff-heading">
      <SectionHead>
        <SectionTitle id="staff-heading">Staff</SectionTitle>
        {table.addForm ? null : (
          <Button variant="ghost" size="portal-sm" onClick={onOpenAdd}>
            <PlusIcon aria-hidden="true" />
            Add staff
          </Button>
        )}
      </SectionHead>
      <StaffTable {...table} showRoleDecision sharedColumns />
    </PortalSection>
  )
}
