import { useState } from "react"

import { formatDate } from "@/components/portal/portal-format"
import type { StaffMember, StaffRole, StaffTableProps } from "@/components/portal/staff-table"
import { STAFF_ROLE_LABELS, type OrgStaffMember, type StaffSetupLinkResponse } from "@/lib/aiw/types"

// Staff management state shared by the employer Team page (cookie BFF) and the
// ops org detail Staff section (operator bearer BFF). Each caller supplies its
// own transport; this owns the add form, the one-time setup link and the
// per-row running states.

export interface StaffActions {
  add: (input: { email: string; role: StaffRole }) => Promise<StaffSetupLinkResponse>
  newSetupLink: (membershipId: string) => Promise<StaffSetupLinkResponse>
  disable: (membershipId: string) => Promise<void>
  /** Reload the staff list after a change. */
  refresh: () => void
  /** Maps a failed request to an add-form message, or null for a page-level error. */
  addErrorMessage: (error: unknown) => string | null
  /** Maps a failed disable to its message, or null for the generic one. */
  disableErrorMessage: (error: unknown) => string | null
  errorMessage: (error: unknown) => string
}

const DATE_TIME = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: "UTC",
})

/** Add-form message for a failed staff add (BFF error code), or null for a page-level error. */
export function staffAddErrorMessage(code: string, emailDomain: string | null): string | null {
  if (code === "email_domain_mismatch") return emailDomain ? `Use an @${emailDomain} address.` : "Use your organization's email domain."
  if (code === "staff_exists") return "This person already has an account."
  if (code === "user_inactive") return "This account is disabled and can't be added."
  return null
}

/** Message for a disable the API refuses (BFF error code), or null for the generic one. */
export function staffDisableErrorMessage(code: string): string | null {
  if (code === "cannot_disable_self") return "You can't disable your own account."
  if (code === "last_org_admin") return "Add another org admin before you disable this one."
  return null
}

export function staffMemberFromDto(member: OrgStaffMember): StaffMember {
  return {
    email: member.email,
    roleLabel: STAFF_ROLE_LABELS[member.role],
    status: member.status,
    lastSignIn: member.last_signed_in_at ? formatDate(member.last_signed_in_at) : null,
  }
}

function setupLinkFromDto(link: StaffSetupLinkResponse) {
  return { email: link.email, url: link.setup_url, expires: `${DATE_TIME.format(new Date(link.expires_at))} UTC` }
}

export function useStaffManagement(members: OrgStaffMember[], emailDomain: string | null, actions: StaffActions) {
  const [addForm, setAddForm] = useState<StaffTableProps["addForm"]>(null)
  const [setupLink, setSetupLink] = useState<StaffTableProps["setupLink"]>(null)
  const [pendingLinkEmail, setPendingLinkEmail] = useState<string | null>(null)
  const [pendingDisableEmail, setPendingDisableEmail] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)

  const membershipId = (email: string) => members.find((member) => member.email === email)?.membership_id

  async function submitAdd({ email, role }: { email: string; role: StaffRole }) {
    let error: string | undefined
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) error = "Enter a work email."
    else if (emailDomain && !email.endsWith(`@${emailDomain}`)) error = `Use an @${emailDomain} address.`
    else if (members.some((member) => member.email === email)) error = "This person already has an account."
    if (error) {
      setAddForm({ error })
      return
    }
    setAddForm({ pending: true })
    setActionError(null)
    try {
      const link = await actions.add({ email, role })
      setAddForm(null)
      setSetupLink(setupLinkFromDto(link))
      actions.refresh()
    } catch (failure) {
      const message = actions.addErrorMessage(failure)
      setAddForm({ error: message ?? undefined })
      if (message === null) setActionError(actions.errorMessage(failure))
    }
  }

  async function rowAction(email: string, kind: "link" | "disable") {
    const id = membershipId(email)
    if (!id) return
    const setPending = kind === "link" ? setPendingLinkEmail : setPendingDisableEmail
    setPending(email)
    setActionError(null)
    // No try/finally: the React Compiler cannot lower a finalizer clause.
    try {
      if (kind === "link") setSetupLink(setupLinkFromDto(await actions.newSetupLink(id)))
      else {
        await actions.disable(id)
        // Disabling revokes the member's setup link, so stop showing it.
        setSetupLink((link) => (link?.email === email ? null : link))
      }
      actions.refresh()
    } catch (failure) {
      setActionError((kind === "disable" ? actions.disableErrorMessage(failure) : null) ?? actions.errorMessage(failure))
    }
    setPending(null)
  }

  return {
    actionError,
    table: {
      members: members.map(staffMemberFromDto),
      emailDomain: emailDomain ?? "",
      addForm,
      onCancelAdd: () => setAddForm(null),
      onSubmitAdd: submitAdd,
      setupLink,
      onDismissSetupLink: () => setSetupLink(null),
      onNewSetupLink: (email: string) => rowAction(email, "link"),
      onDisable: (email: string) => rowAction(email, "disable"),
      pendingLinkEmail,
      pendingDisableEmail,
    } satisfies Omit<StaffTableProps, "readOnly" | "showRoleDecision" | "selfEmail">,
    openAdd: () => {
      setActionError(null)
      setAddForm({})
    },
  }
}
