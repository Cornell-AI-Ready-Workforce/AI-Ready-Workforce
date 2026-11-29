import { connection } from "next/server"
import type { Metadata } from "next"
import { notFound } from "next/navigation"

import { SetupLinkExpiredCard } from "@/components/portal/portal-auth"
import { StaffSetup } from "@/components/portal/staff-sign-in"
import { AiwApiError, type StaffSetupContext } from "@/lib/aiw/types"
import { loadOrgPublic, loadStaffSetupContext } from "@/lib/aiw/org-portal-loaders"

export const instant = false
export const metadata: Metadata = { title: "Set your password" }

/** The setup context, or null for a link that is used, revoked or past its seven-day lifetime. */
async function setupContext(token: string): Promise<StaffSetupContext | null> {
  try {
    return await loadStaffSetupContext(token)
  } catch (error) {
    if (!(error instanceof AiwApiError)) throw error
    if (error.status === 404) notFound()
    if (error.status === 410) return null
    throw error
  }
}

export default async function SetupPage({ params }: { params: Promise<{ token: string }> }) {
  await connection()

  const { token } = await params
  const context = await setupContext(token)
  if (context) return <StaffSetup orgName={context.organization.name} email={context.email} token={token} />
  const org = await loadOrgPublic()
  return <SetupLinkExpiredCard orgName={org.name} />
}
