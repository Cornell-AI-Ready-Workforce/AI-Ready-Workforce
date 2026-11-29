import { redirect } from "next/navigation"
import { connection } from "next/server"

import { EmployeeInvalidLinkPage, EmployeeStartPage } from "@/components/portal/employee-link-pages"
import { ORGANIZATION_REFUSALS } from "@/lib/aiw/link-unavailable"
import { loadEmployeeLinkContext, loadOrgPublic } from "@/lib/aiw/org-portal-loaders"
import { AiwApiError } from "@/lib/aiw/types"

export const instant = false

/** Round-3 mock org mark ("ACM" for Acme): a one-word name keeps its first three letters; longer names use initials. */
function orgMark(name: string): string {
  const words = name.trim().split(/\s+/)
  return (words.length === 1 ? words[0].slice(0, 3) : words.slice(0, 3).map((word) => word[0]).join("")).toUpperCase()
}

export default async function EmployeeLinkPage({ params }: { params: Promise<{ token: string }> }) {
  await connection()
  const { token } = await params
  let organization
  let valid = true
  try {
    organization = (await loadEmployeeLinkContext(token)).organization
  } catch (error) {
    // The API answers every invalid link (unknown, expired, revoked, closed run, other org) the same way.
    if (!(error instanceof AiwApiError) || ![404, 409, 410].includes(error.status)) throw error
    // A suspended or archived organization refuses a valid link: show "can't start yet", as the Start route does.
    if (error.status === 409 && ORGANIZATION_REFUSALS.has(error.errorCode)) redirect("/link-unavailable?reason=not_ready")
    organization = await loadOrgPublic()
    valid = false
  }
  const mark = orgMark(organization.name)
  return (
    <div data-register="portal" className="contents">
      {valid ? (
        <EmployeeStartPage orgName={organization.name} orgMark={mark} startAction={`/l/${encodeURIComponent(token)}/start`} />
      ) : (
        <EmployeeInvalidLinkPage orgName={organization.name} orgMark={mark} />
      )}
    </div>
  )
}
