"use client"

import { dashboardFromDto } from "@/components/portal/dashboard-from-dto"
import type { DashboardGroup, DashboardRange } from "@/components/portal/dashboard-types"
import { EmployerDashboard } from "@/components/portal/employer-dashboard"
import { PendingButton } from "@/components/portal/portal-form"
import { PageHead, PageHeadGroup, PageTitle, PortalPage } from "@/components/portal/portal-page"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { endPageReady } from "@/lib/aiw/page-timings"
import type { OrgDashboardResponse } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// Dashboard page body for the org host and the operator read-only view.

export function OrgDashboard({
  dto,
  loading = false,
  onGroupChange,
  onRangeChange,
}: {
  dto: OrgDashboardResponse
  /** A new range or group is loading. */
  loading?: boolean
  onGroupChange: (group: DashboardGroup) => void
  onRangeChange: (range: DashboardRange) => void
}) {
  return (
    <div
      // The org-host dashboard is usable at the first commit with no range or
      // group still loading (lib/aiw/page-timings).
      ref={(node) => {
        if (node && !loading) endPageReady("organization", "ok")
      }}
      aria-busy={loading || undefined}
      className={cn(loading && "opacity-60 transition-opacity")}
    >
      <EmployerDashboard {...dashboardFromDto(dto, { onGroupChange, onRangeChange })} />
    </div>
  )
}

/** Explicit dashboard failure; never a dashboard with made-up numbers. */
export function DashboardUnavailable({
  message,
  onRetry,
  retrying = false,
}: {
  message: string
  onRetry?: () => void
  /** The retry is loading. */
  retrying?: boolean
}) {
  return (
    <PortalPage>
      <PageHead>
        <PageHeadGroup>
          <PageTitle>Dashboard</PageTitle>
        </PageHeadGroup>
      </PageHead>
      <Alert
        ref={(node) => {
          if (node) endPageReady("organization", "error")
        }}
        className="max-w-xl"
      >
        <AlertTitle>Dashboard unavailable</AlertTitle>
        <AlertDescription className="flex flex-col items-start gap-3">
          {message}
          {onRetry ? (
            <PendingButton type="button" variant="neutral" size="portal-sm" pending={retrying} onClick={onRetry}>
              Try again
            </PendingButton>
          ) : null}
        </AlertDescription>
      </Alert>
    </PortalPage>
  )
}

/** Message for a failed dashboard read, by HTTP status. */
