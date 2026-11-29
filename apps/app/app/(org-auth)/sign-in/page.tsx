import { connection } from "next/server"
import type { Metadata } from "next"
import { notFound } from "next/navigation"

import { StaffSignIn } from "@/components/portal/staff-sign-in"
import { loadOrgPublic } from "@/lib/aiw/org-portal-loaders"

export const instant = false
export const metadata: Metadata = { title: "Sign in" }

export default async function SignInPage() {
  await connection()

  const org = await loadOrgPublic()
  // Password sign-in only; SSO organizations sign in through their identity provider.
  if (org.staff_auth_mode !== "password") notFound()
  return <StaffSignIn orgName={org.name} emailDomain={org.allowed_email_domain} />
}
