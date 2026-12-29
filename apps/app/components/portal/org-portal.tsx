"use client"

import { useState, useTransition, type ReactNode } from "react"
import { useRouter } from "next/navigation"

import type { DashboardRange } from "@/components/portal/dashboard-types"
import { EmployeeResetSection } from "@/components/portal/employee-reset"
import { EmployerTeam } from "@/components/portal/employer-team"
import { dashboardErrorMessage } from "@/components/portal/dashboard-from-dto"
import { DashboardUnavailable, OrgDashboard } from "@/components/portal/org-dashboard"
import { EmployerShell, type EmployerShellPage } from "@/components/portal/portal-shell"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { staffAddErrorMessage, staffDisableErrorMessage, useStaffManagement } from "@/hooks/use-staff-management"
import {
  STAFF_ROLE_LABELS,
  type EmployeeResetResponse,
  type OrgDashboardResponse,
  type OrgStaffMember,
  type OrgStaffRole,
  type StaffSetupLinkResponse,
} from "@/lib/aiw/types"
import { PortalRequestError, portalErrorMessage, portalRequest } from "@/lib/portal-client"

// Org-host employer portal (WS23): shell, dashboard and team, wired to the
// cookie-authenticated portal BFF.

export function OrgPortalShell({
  orgName,
  email,
  role,
  page,
  children,
}: {
  orgName: string
  email: string
  role: OrgStaffRole
  page: EmployerShellPage
  children: ReactNode
}) {
  const [signOut, setSignOut] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })

  async function onSignOut() {
    setSignOut({ pending: true, error: null })
    try {
      await portalRequest("/api/staff-auth/session", { method: "DELETE" })
      // A full load drops the pages and cached data Activity kept for the signed-out member.
      window.location.replace("/sign-in")
    } catch (error) {
      setSignOut({ pending: false, error: portalErrorMessage(error) })
    }
  }

  return (
    <EmployerShell
      orgName={orgName}
      page={page}
      dashboardHref="/dashboard"
      teamHref="/team"
      viewer={{ kind: "staff", email, roleLabel: STAFF_ROLE_LABELS[role], onSignOut, signOutPending: signOut.pending }}
    >
      {signOut.error ? <PageAlert>{signOut.error}</PageAlert> : null}
      {children}
    </EmployerShell>
  )
}

function PageAlert({ children }: { children: ReactNode }) {
  return (
    <div className="px-[44px] pt-4 max-[760px]:px-4">
      <Alert className="max-w-xl">
        <AlertDescription>{children}</AlertDescription>
      </Alert>
    </div>
  )
}

/** Dashboard body; range and group live in the URL so the server loader reads them. */
export function OrgPortalDashboard({ dto }: { dto: OrgDashboardResponse }) {
  const router = useRouter()
  const [loading, startTransition] = useTransition()

  function navigate(range: DashboardRange, group: string) {
    startTransition(() => router.push(`/dashboard?${new URLSearchParams({ range: String(range), group })}`))
  }

  return (
    <OrgDashboard
      dto={dto}
      loading={loading}
      onGroupChange={(group) => navigate(dto.window.range_days, group)}
      onRangeChange={(range) => navigate(range, dto.group)}
    />
  )
}

export function OrgPortalDashboardUnavailable({ status }: { status: number }) {
  const router = useRouter()
  const [retrying, startTransition] = useTransition()
  return (
    <DashboardUnavailable
      message={dashboardErrorMessage(status)}
      onRetry={() => startTransition(() => router.refresh())}
      retrying={retrying}
    />
  )
}

export function OrgPortalTeam({
  members,
  emailDomain,
  canManage,
  selfEmail,
}: {
  members: OrgStaffMember[]
  emailDomain: string | null
  /** Only org admins manage teammates and reset employee tasks. */
  canManage: boolean
  /** The signed-in member's email. */
  selfEmail: string
}) {
  const router = useRouter()
  const staff = useStaffManagement(members, emailDomain, {
    add: (input) => portalRequest<StaffSetupLinkResponse>("/api/org-portal/staff", { method: "POST", body: input }),
    newSetupLink: (id) =>
      portalRequest<StaffSetupLinkResponse>(`/api/org-portal/staff/${encodeURIComponent(id)}/setup-link`, { method: "POST" }),
    disable: (id) => portalRequest<void>(`/api/org-portal/staff/${encodeURIComponent(id)}/disable`, { method: "POST" }),
    refresh: () => router.refresh(),
    addErrorMessage: (error) => (error instanceof PortalRequestError ? staffAddErrorMessage(error.code, emailDomain) : null),
    disableErrorMessage: (error) => (error instanceof PortalRequestError ? staffDisableErrorMessage(error.code) : null),
    errorMessage: portalErrorMessage,
  })

  return (
    <>
      {staff.actionError ? <PageAlert>{staff.actionError}</PageAlert> : null}
      <EmployerTeam {...staff.table} readOnly={!canManage} selfEmail={selfEmail} onOpenAdd={staff.openAdd}>
        {canManage ? (
          <EmployeeResetSection
            onReset={(input) => portalRequest<EmployeeResetResponse>("/api/org-portal/employee-reset", { method: "POST", body: input })}
            describeFailure={(error) => {
              const response = error instanceof PortalRequestError ? error : null
              return { status: response?.status ?? 0, code: response?.code ?? "", message: portalErrorMessage(error) }
            }}
          />
        ) : null}
      </EmployerTeam>
    </>
  )
}
