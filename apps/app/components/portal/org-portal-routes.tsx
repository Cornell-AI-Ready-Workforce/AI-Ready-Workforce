import "server-only"

import { connection } from "next/server"
import { notFound } from "next/navigation"

import type { DashboardRange } from "@/components/portal/dashboard-types"
import {
  OrgPortalDashboard,
  OrgPortalDashboardUnavailable,
  OrgPortalShell,
  OrgPortalTeam,
} from "@/components/portal/org-portal"
import { loadOrgPortalDashboard, loadOrgPortalSession, loadOrgPortalStaff, loadOrgPublic } from "@/lib/aiw/org-portal-loaders"
import { AiwApiError, type CurrentUserSession, type OrgDashboardResponse, type OrgStaffRole } from "@/lib/aiw/types"

// Org-host Dashboard and Team pages (WS23). A signed-out visitor is sent to
// /sign-in by the session loader; a disabled feature is a 404.

type SearchParams = Promise<Record<string, string | string[] | undefined>>

// loadOrgPortalSession admits only org_admin and org_staff.
const orgRole = (session: CurrentUserSession): OrgStaffRole => (session.role === "org_admin" ? "org_admin" : "org_staff")

// Without a group the API picks the default (the first scenario with employees, as in the mock).
function dashboardQuery(params: Record<string, string | string[] | undefined>): { range: DashboardRange; group?: string } {
  const range = Number(params.range)
  return {
    range: range === 7 || range === 90 ? range : 30,
    group: typeof params.group === "string" && params.group ? params.group : undefined,
  }
}

/** The dashboard, or the status of an API failure the page reports. */
async function dashboardOrStatus(range: DashboardRange, group?: string): Promise<OrgDashboardResponse | number> {
  try {
    return await loadOrgPortalDashboard(range, group)
  } catch (error) {
    if (!(error instanceof AiwApiError)) throw error
    if (error.status === 404) notFound()
    if (error.status >= 500) return error.status
    throw error
  }
}

export async function OrgDashboardRoute({ searchParams }: { searchParams: SearchParams }) {
  await connection()

  const dashboardRequest = searchParams.then((params) => {
    const { range, group } = dashboardQuery(params)
    return dashboardOrStatus(range, group)
  })
  void dashboardRequest.catch(() => {})
  const session = await loadOrgPortalSession("dashboard")
  const dashboard = await dashboardRequest
  return (
    <OrgPortalShell orgName={session.organization_name} email={session.email} role={orgRole(session)} page="dashboard">
      {typeof dashboard === "number" ? (
        <OrgPortalDashboardUnavailable status={dashboard} />
      ) : (
        <OrgPortalDashboard dto={dashboard} />
      )}
    </OrgPortalShell>
  )
}

export async function OrgTeamRoute() {
  await connection()

  const data = Promise.all([loadOrgPortalStaff(), loadOrgPublic()])
  void data.catch(() => {})
  const session = await loadOrgPortalSession("team")
  const [staff, org] = await data
  const role = orgRole(session)
  return (
    <OrgPortalShell orgName={session.organization_name} email={session.email} role={role} page="team">
      <OrgPortalTeam
        members={staff.items}
        emailDomain={org.allowed_email_domain}
        canManage={role === "org_admin"}
        selfEmail={session.email}
      />
    </OrgPortalShell>
  )
}
