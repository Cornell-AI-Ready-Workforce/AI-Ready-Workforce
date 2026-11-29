import "server-only"

import { cache } from "react"
import { headers } from "next/headers"
import { notFound } from "next/navigation"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { requireStaffApiContext } from "@/lib/aiw/staff-api"
import { resolveAiwHost } from "@/lib/org-host"
import { readStoredStaffToken } from "@/lib/staff-session"
import type { OrgDashboardResponse, OrgPublicResponse, OrgStaffListResponse, StaffSetupContext } from "@/lib/aiw/types"

async function orgSlug(): Promise<string> {
  const host = resolveAiwHost((await headers()).get("host"))
  if (host.kind !== "organization" || !host.orgSlug) notFound()
  return host.orgSlug
}

export async function loadOrgPortalSession(feature?: "dashboard" | "team") {
  const context = await requireStaffApiContext(["org_admin", "org_staff"])
  if (feature && !context.session.portal_features?.includes(feature)) notFound()
  return context.session
}

export const loadOrgPublic = cache(async (): Promise<OrgPublicResponse> => {
  return createAiwClientFromEnv().getOrgPublic(await orgSlug())
})

export async function loadStaffSetupContext(token: string): Promise<StaffSetupContext> {
  return createAiwClientFromEnv().inspectStaffSetup(token, await orgSlug(), forwardedClientIp(await headers()))
}

export async function loadEmployeeLinkContext(token: string) {
  return createAiwClientFromEnv().inspectEmployeeLink(token, await orgSlug(), forwardedClientIp(await headers()))
}

async function loadOrgPortalData<T>(
  feature: "dashboard" | "team",
  read: (client: ReturnType<typeof createAiwClientFromEnv>, token: string, slug: string) => Promise<T>,
): Promise<T> {
  const data = (async () => {
    const token = await readStoredStaffToken()
    if (!token) throw new Error("Staff session token is missing.")
    return read(createAiwClientFromEnv(), token, await orgSlug())
  })()
  // Session, role and feature failures take precedence over speculative data errors.
  void data.catch(() => {})
  await loadOrgPortalSession(feature)
  return data
}

export async function loadOrgPortalStaff(): Promise<OrgStaffListResponse> {
  return loadOrgPortalData("team", (client, token, slug) => client.getOrgPortalStaff(token, slug))
}

export async function loadOrgPortalDashboard(range: 7 | 30 | 90 = 30, group?: string): Promise<OrgDashboardResponse> {
  return loadOrgPortalData("dashboard", (client, token, slug) => client.getOrgPortalDashboard(token, slug, range, group))
}
