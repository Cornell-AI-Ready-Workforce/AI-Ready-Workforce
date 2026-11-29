import "server-only"

import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { STAFF_READ_ROLES, type AuthTokenResponse, type CurrentUserSession, type StaffSessionRole } from "@/lib/aiw/types"
import { readStoredStaffToken, requireCurrentStaffSession } from "@/lib/staff-session"
import { headers } from "next/headers"
import { notFound } from "next/navigation"
import { portalFeatureForPath } from "@/lib/portal-features"

export interface StaffApiContext {
  client: ReturnType<typeof createAiwClientFromEnv>
  session: CurrentUserSession
  token: string
}

export async function requireStaffApiContext(allowedRoles?: StaffSessionRole[]): Promise<StaffApiContext> {
  const session = await requireCurrentStaffSession()
  const path = (await headers()).get("x-aiw-pathname")
  const feature = path ? portalFeatureForPath(path) : null
  if (feature && !session.portal_features?.includes(feature)) notFound()
  if (allowedRoles && !allowedRoles.includes(session.role)) notFound()
  const token = await readStoredStaffToken()
  if (!token) {
    throw new Error("Staff session token is missing.")
  }
  return {
    client: createAiwClientFromEnv(),
    session,
    token,
  }
}

export async function issueCandidateTokenForCurrentOrg(
  candidateId?: string,
  expiresInSeconds?: number,
): Promise<{ auth: AuthTokenResponse; context: StaffApiContext }> {
  const context = await requireStaffApiContext(STAFF_READ_ROLES)
  const auth = await context.client.issueToken("candidate", candidateId ?? context.client.config.candidateUserId, {
    organizationId: context.session.organization_id,
    expiresInSeconds,
  })
  return { auth, context }
}
