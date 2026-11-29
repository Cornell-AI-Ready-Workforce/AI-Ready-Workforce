"use client"

import { type ReactNode } from "react"
import Link from "next/link"
import { DownloadIcon, PlusIcon } from "lucide-react"

import {
  dateCellClassName,
  formatCount,
  numericCellClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import { PendingButton } from "@/components/portal/portal-form"
import {
  NameLink,
  PageHead,
  PageHeadGroup,
  PageTitle,
  PortalPage,
  RuledBlock,
  SubLine,
} from "@/components/portal/portal-page"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { Spinner } from "@/components/ui/spinner"
import { StatusBadge } from "@/components/ui/status-badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import type { StatusDisplay } from "@/lib/aiw/status-display"
import { cn } from "@/lib/utils"

export interface OpsReadFailure {
  code: string
  detail: string
}

export interface OpsOrganizationRow {
  slug: string
  name: string
  host: string
  /** Null for an organization without an allowed domain (SSO). */
  emailDomain: string | null
  /** Null until the API reports the count. */
  scenarioCount: number | null
  staffCount: number | null
  employeesEntered: number | null
  employeesCompleted: number | null
  /** Formatted date, or null before any activity. */
  lastActivity: string | null
  href: string
  /** Set when the organization's data could not be read. */
  readFailure: (OpsReadFailure & { status: StatusDisplay }) | null
  /** Why the employee counts and last activity are missing. */
  activityError: OpsReadFailure | null
}

export interface OpsOrganizationsPagination {
  start: number
  end: number
  total: number
  /** The next page is loading; the current one stays on screen. */
  loading: boolean
  onPrevious?: () => void
  onNext?: () => void
}

export interface OpsOrganizationsProps {
  organizations: OpsOrganizationRow[]
  onCreate: () => void
  /** Platform-wide raw candidate data export (all organizations). */
  onDownloadCandidateData: () => void
  downloadingCandidateData?: boolean
  /** Shown above the table, e.g. a download failure. */
  notice?: ReactNode
  pagination: OpsOrganizationsPagination
}

function count(value: number | null): string {
  return value === null ? "—" : formatCount(value)
}

function ReadFailure({ code, detail }: OpsReadFailure) {
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-2">
      <span className="font-mono text-[12px] text-[var(--ops-text-muted)]">{code}</span>
      <span className="text-[13px] text-[var(--ops-text-subtle)]">{detail}</span>
    </span>
  )
}

/** Operator "Organizations" page body. */
export function OpsOrganizations({
  organizations,
  onCreate,
  onDownloadCandidateData,
  downloadingCandidateData = false,
  notice,
  pagination,
}: OpsOrganizationsProps) {
  const numeric = numericCellClassName
  return (
    <PortalPage>
      <PageHead>
        <PageHeadGroup>
          <PageTitle>Organizations</PageTitle>
        </PageHeadGroup>
        <div className="flex flex-wrap items-center gap-2">
          <PendingButton
            type="button"
            variant="neutral"
            size="portal"
            pending={downloadingCandidateData}
            onClick={onDownloadCandidateData}
          >
            {downloadingCandidateData ? null : <DownloadIcon aria-hidden="true" />}
            Download raw candidate data
          </PendingButton>
          <Button variant="primary" size="portal" onClick={onCreate}>
            <PlusIcon aria-hidden="true" />
            Create organization
          </Button>
        </div>
      </PageHead>
      {notice}
      <RuledBlock>
        <Table className={cn(portalTableClassName, "min-w-[720px]")}>
          <TableHeader>
            <TableRow>
              <TableHead>Organization</TableHead>
              <TableHead>Email domain</TableHead>
              <TableHead className="text-right">Scenarios</TableHead>
              <TableHead className="text-right">Staff</TableHead>
              <TableHead className="text-right">Entered</TableHead>
              <TableHead className="text-right">Completed</TableHead>
              <TableHead>Last activity</TableHead>
              <TableHead className="text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {organizations.map((org) => (
              <TableRow key={org.slug}>
                <TableCell>
                  <NameLink href={org.href}>{org.name}</NameLink>
                  <SubLine>{org.host}</SubLine>
                  {org.readFailure ? (
                    <span className="mt-1 flex flex-wrap items-center gap-2">
                      <StatusBadge display={org.readFailure.status} size="portal" />
                      <ReadFailure code={org.readFailure.code} detail={org.readFailure.detail} />
                    </span>
                  ) : null}
                </TableCell>
                <TableCell>{org.emailDomain ? `@${org.emailDomain}` : "—"}</TableCell>
                <TableCell className={numeric}>{count(org.scenarioCount)}</TableCell>
                <TableCell className={numeric}>{count(org.staffCount)}</TableCell>
                {org.activityError ? (
                  <TableCell colSpan={3}>
                    <ReadFailure code={org.activityError.code} detail={org.activityError.detail} />
                  </TableCell>
                ) : (
                  <>
                    <TableCell className={numeric}>{count(org.employeesEntered)}</TableCell>
                    <TableCell className={numeric}>{count(org.employeesCompleted)}</TableCell>
                    <TableCell className={dateCellClassName}>{org.lastActivity ?? "—"}</TableCell>
                  </>
                )}
                <TableCell className="text-right">
                  <Link href={org.href} className={cn(buttonVariants({ variant: "neutral", size: "portal-sm" }))}>
                    Open
                  </Link>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </RuledBlock>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[14px] text-[var(--ops-text-subtle)]">
        <span role="status" aria-live="polite" aria-atomic="true" className="inline-flex items-center gap-2 tabular-nums">
          Showing {pagination.start}–{pagination.end} of {formatCount(pagination.total)}
          {pagination.loading ? (
            <span className="inline-flex items-center gap-1.5">
              <Spinner aria-hidden="true" className="size-3" />
              <span>Refreshing…</span>
            </span>
          ) : null}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="neutral"
            size="portal-sm"
            disabled={!pagination.onPrevious || pagination.loading}
            onClick={pagination.onPrevious}
          >
            Previous
          </Button>
          <Button variant="neutral" size="portal-sm" disabled={!pagination.onNext || pagination.loading} onClick={pagination.onNext}>
            Next
          </Button>
        </div>
      </div>
    </PortalPage>
  )
}
