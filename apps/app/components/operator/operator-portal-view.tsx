"use client"

import { startTransition, useState } from "react"
import { useRouter } from "next/navigation"

import { OperatorLoading, OperatorReadError, useOperatorQuery } from "@/components/operator/operator-query"
import { OperatorSessionGate, type ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import type { DashboardRange } from "@/components/portal/dashboard-types"
import { EmployerTeam } from "@/components/portal/employer-team"
import { dashboardErrorMessage } from "@/components/portal/dashboard-from-dto"
import { DashboardUnavailable, OrgDashboard } from "@/components/portal/org-dashboard"
import { EmployerShell } from "@/components/portal/portal-shell"
import { staffMemberFromDto } from "@/hooks/use-staff-management"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { useOperatorSessionExpiry } from "@/hooks/use-operator-session-expiry"
import {
  exitOperatorPortalView,
  fetchOperatorOrganization,
  fetchOperatorPortalViewDashboard,
  fetchOperatorPortalViewStaff,
  fetchOperatorSession,
  OperatorApiError,
  operatorErrorMessage,
} from "@/lib/aiw/operator-client"

export type OperatorPortalPage = "dashboard" | "team"

// Read-only operator view of an organization's portal (WS23): the employer
// shell with the operator banner. Reads use the operator bearer through the
// portal-view BFF routes; there are no write controls.

function DashboardBody({ session, organizationId }: { session: ActiveOperatorSession; organizationId: string }) {
  // No group until the viewer picks one: the API default applies, as on the employer page.
  const [query, setQuery] = useState<{ range: DashboardRange; group?: string }>({ range: 30 })
  const dashboard = useOperatorQuery(session, ["portal-view", organizationId, "dashboard", query.range, query.group], (signal) =>
    fetchOperatorPortalViewDashboard(session.token, organizationId, query, signal),
  )
  if (dashboard.isPending) return <OperatorLoading label="Loading dashboard" />
  if (dashboard.isError) {
    const status = dashboard.error instanceof OperatorApiError ? dashboard.error.status : 0
    return <DashboardUnavailable message={dashboardErrorMessage(status)} onRetry={() => void dashboard.refetch()} />
  }
  return (
    <OrgDashboard
      dto={dashboard.data}
      loading={dashboard.isFetching}
      onGroupChange={(group) => setQuery((current) => ({ ...current, group }))}
      onRangeChange={(range) => setQuery((current) => ({ ...current, range }))}
    />
  )
}

// Read only: the table gets no-op handlers and renders no actions or form.
const noop = () => undefined

function TeamBody({ session, organizationId }: { session: ActiveOperatorSession; organizationId: string }) {
  const staff = useOperatorQuery(session, ["portal-view", organizationId, "staff"], (signal) =>
    fetchOperatorPortalViewStaff(session.token, organizationId, signal),
  )
  if (staff.isPending) return <OperatorLoading label="Loading team" />
  if (staff.isError) return <OperatorReadError title="Couldn't load the team" error={staff.error} onRetry={() => void staff.refetch()} />
  return (
    <EmployerTeam
      readOnly
      members={staff.data.items.map(staffMemberFromDto)}
      emailDomain=""
      addForm={null}
      setupLink={null}
      onOpenAdd={noop}
      onCancelAdd={noop}
      onSubmitAdd={noop}
      onDismissSetupLink={noop}
      onNewSetupLink={noop}
      onDisable={noop}
    />
  )
}

function PortalViewShell({
  session,
  organizationId,
  page,
}: {
  session: ActiveOperatorSession
  organizationId: string
  page: OperatorPortalPage
}) {
  const router = useRouter()
  const [exit, setExit] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  useOperatorSessionExpiry(session.expiresAt, session.onSessionExpired)
  const organization = useOperatorQuery(session, ["organization", organizationId], (signal) =>
    fetchOperatorOrganization(session.token, organizationId, signal),
  )
  const identity = useOperatorQuery(session, ["session"], (signal) => fetchOperatorSession(session.token, signal))
  const detailHref = `/operator/organizations/${encodeURIComponent(organizationId)}`
  const viewHref = (target: OperatorPortalPage) => `${detailHref}/view/${target}`

  async function onExit() {
    setExit({ pending: true, error: null })
    try {
      await exitOperatorPortalView(session.token, organizationId)
      // Activity keeps this page mounted, so reset it in the same transition as the navigation.
      startTransition(() => {
        setExit({ pending: false, error: null })
        router.push(detailHref)
      })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setExit({ pending: false, error: operatorErrorMessage(error) })
    }
  }

  if (organization.isPending) return <OperatorLoading label="Loading organization" />
  if (organization.isError) {
    return <OperatorReadError title="Couldn't load the organization" error={organization.error} onRetry={() => void organization.refetch()} />
  }
  if (identity.isPending) return <OperatorLoading label="Loading operator identity" />
  if (identity.isError) {
    return <OperatorReadError title="Couldn't load operator identity" error={identity.error} onRetry={() => void identity.refetch()} />
  }

  return (
    <EmployerShell
      orgName={organization.data.name}
      page={page}
      dashboardHref={viewHref("dashboard")}
      teamHref={viewHref("team")}
      viewer={{ kind: "operator", operatorEmail: identity.data.subject, onExit, exitPending: exit.pending }}
    >
      {exit.error ? (
        <div className="px-[44px] pt-4 max-[760px]:px-4">
          <Alert className="max-w-xl">
            <AlertTitle>Exit failed</AlertTitle>
            <AlertDescription>{exit.error}</AlertDescription>
          </Alert>
        </div>
      ) : null}
      {page === "dashboard" ? (
        <DashboardBody session={session} organizationId={organizationId} />
      ) : (
        <TeamBody session={session} organizationId={organizationId} />
      )}
    </EmployerShell>
  )
}

export function OperatorPortalView({ organizationId, page }: { organizationId: string; page: OperatorPortalPage }) {
  return (
    <OperatorSessionGate>
      {(session) => <PortalViewShell key={session.expiresAt} session={session} organizationId={organizationId} page={page} />}
    </OperatorSessionGate>
  )
}
