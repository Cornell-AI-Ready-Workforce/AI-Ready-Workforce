"use client"

import { useRef, useState, type FormEvent, type ReactNode } from "react"
import { BanIcon, CheckIcon, CircleAlertIcon, ClockIcon, CopyIcon, EyeIcon } from "lucide-react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { DECISION } from "@/components/portal/decisions"
import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import {
  dateCellClassName,
  portalEvenRowsClassName,
  portalFixedTableClassName,
  portalTableClassName,
} from "@/components/portal/portal-format"
import { EmailText, RuledBlock } from "@/components/portal/portal-page"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { StatusBadge } from "@/components/ui/status-badge"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { describeStaffAccountStatus } from "@/lib/aiw/status-display"
import type { OrgStaffRole } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

export type StaffAccountStatus = "active" | "pending" | "expired" | "disabled"

export type StaffRole = OrgStaffRole

const ROLE_ITEMS = [
  { value: "org_staff", label: "Staff" },
  { value: "org_admin", label: "Org admin" },
] as const

export interface StaffMember {
  email: string
  roleLabel: string
  status: StaffAccountStatus
  /** Formatted last sign-in, or null if never. */
  lastSignIn: string | null
}

export interface StaffSetupLink {
  email: string
  url: string
  /** Formatted expiry, e.g. "Oct 7, 2026, 2:20 PM UTC". */
  expires: string
}

export interface StaffAddForm {
  /** Server-side failure detail for the email field. */
  error?: string
  pending?: boolean
}

export interface StaffTableProps {
  members: StaffMember[]
  /** Operator view of an employer Team page: no row actions, no form. */
  readOnly?: boolean
  /** The signed-in member, who gets no Disable on their own row. */
  selfEmail?: string | null
  /** Show the Role `?` (ops org detail only). */
  showRoleDecision?: boolean
  /** Use the column widths that the tables of ops org detail share. */
  sharedColumns?: boolean
  /** Allowed email domain, for the email placeholder. */
  emailDomain: string
  /** Inline add form; null while closed. */
  addForm: StaffAddForm | null
  onCancelAdd: () => void
  onSubmitAdd: (input: { email: string; role: StaffRole }) => void
  /** The one-time setup link just created; shown until Done. */
  setupLink: StaffSetupLink | null
  onDismissSetupLink: () => void
  onNewSetupLink: (email: string) => void
  onDisable: (email: string) => void
  /** Email whose setup link is being created from a row action. */
  pendingLinkEmail?: string | null
  /** Email whose account is being disabled. */
  pendingDisableEmail?: string | null
}

const STATUS_ICON: Record<StaffAccountStatus, ReactNode> = {
  active: <CheckIcon aria-hidden="true" />,
  pending: <ClockIcon aria-hidden="true" />,
  expired: <CircleAlertIcon aria-hidden="true" />,
  disabled: <BanIcon aria-hidden="true" />,
}

/**
 * Staff accounts table with the inline add form and the one-time setup-link
 * panel. Shared by ops org detail and the employer Team page.
 */
export function StaffTable({
  members,
  readOnly = false,
  selfEmail = null,
  showRoleDecision = false,
  sharedColumns = false,
  emailDomain,
  addForm,
  onCancelAdd,
  onSubmitAdd,
  setupLink,
  onDismissSetupLink,
  onNewSetupLink,
  onDisable,
  pendingLinkEmail = null,
  pendingDisableEmail = null,
}: StaffTableProps) {
  const self = selfEmail?.toLowerCase() ?? null
  return (
    <>
      {addForm && !readOnly ? (
        <AddStaffForm emailDomain={emailDomain} form={addForm} onCancel={onCancelAdd} onSubmit={onSubmitAdd} />
      ) : null}
      {setupLink && !readOnly ? <SetupLinkPanel link={setupLink} onDone={onDismissSetupLink} /> : null}
      <RuledBlock>
        {/* On its own, the table gives the row actions their room first; a long email wraps. */}
        <Table
          className={cn(
            portalTableClassName,
            sharedColumns ? portalFixedTableClassName : "min-w-[720px] [&_td]:[overflow-wrap:anywhere]",
            portalEvenRowsClassName,
          )}
        >
          <TableHeader>
            <TableRow>
              <TableHead className="w-[36%]">Email</TableHead>
              <TableHead className="w-[11%]">
                Role
                {showRoleDecision ? <DecisionMarker tip={DECISION.staffRoles} /> : null}
              </TableHead>
              <TableHead className="w-[17%]">Status</TableHead>
              <TableHead>Last sign-in</TableHead>
              <TableHead className="w-[220px] text-right">
                <span className="sr-only">Actions</span>
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {members.length === 0 ? (
              <TableRow>
                <TableCell colSpan={5} data-empty="">
                  No staff
                </TableCell>
              </TableRow>
            ) : (
              members.map((member) => (
                <TableRow key={member.email}>
                  <TableCell className="font-medium text-[var(--color-heading)]">
                    <EmailText email={member.email} />
                  </TableCell>
                  <TableCell className="whitespace-nowrap!">{member.roleLabel}</TableCell>
                  <TableCell>
                    <StatusBadge
                      display={describeStaffAccountStatus(member.status)}
                      icon={STATUS_ICON[member.status]}
                      size="portal"
                    />
                  </TableCell>
                  <TableCell className={dateCellClassName}>{member.lastSignIn ?? "—"}</TableCell>
                  <TableCell>
                    {readOnly || member.status === "disabled" ? null : (
                      <div className="flex flex-nowrap justify-end gap-1.5">
                        <PendingButton
                          type="button"
                          variant="neutral"
                          size="portal-sm"
                          pending={pendingLinkEmail === member.email}
                          onClick={() => onNewSetupLink(member.email)}
                        >
                          New setup link
                        </PendingButton>
                        {member.email.toLowerCase() === self ? null : (
                          <PendingButton
                            type="button"
                            variant="neutral"
                            size="portal-sm"
                            pending={pendingDisableEmail === member.email}
                            onClick={() => onDisable(member.email)}
                          >
                            Disable
                          </PendingButton>
                        )}
                      </div>
                    )}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </RuledBlock>
    </>
  )
}

function AddStaffForm({
  emailDomain,
  form,
  onCancel,
  onSubmit,
}: {
  emailDomain: string
  form: StaffAddForm
  onCancel: () => void
  onSubmit: (input: { email: string; role: StaffRole }) => void
}) {
  const [role, setRole] = useState<StaffRole>("org_staff")
  const pending = form.pending ?? false

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const email = String(new FormData(event.currentTarget).get("email") ?? "").trim().toLowerCase()
    onSubmit({ email, role })
  }

  return (
    <form
      noValidate
      onSubmit={handleSubmit}
      className="grid grid-cols-[minmax(0,2fr)_minmax(0,1fr)_auto] items-end gap-3 border-t border-[var(--color-border-default)] pt-4 max-[760px]:grid-cols-[minmax(0,1fr)]"
    >
      <PortalField label="Work email" htmlFor="staff-email">
        <Input
          id="staff-email"
          name="email"
          type="email"
          autoComplete="off"
          autoFocus
          placeholder={`name@${emailDomain}`}
          aria-invalid={form.error ? true : undefined}
          aria-describedby={form.error ? "staff-email-error" : undefined}
          className={portalInputClassName}
        />
        {form.error ? <FieldError id="staff-email-error">{form.error}</FieldError> : null}
      </PortalField>
      <PortalField label="Role" htmlFor="staff-role">
        <Select
          items={ROLE_ITEMS}
          value={role}
          onValueChange={(value) => {
            if (value) setRole(value)
          }}
        >
          <SelectTrigger id="staff-role" size="portal" className="w-full text-portal-body">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {ROLE_ITEMS.map((item) => (
              <SelectItem key={item.value} value={item.value}>
                {item.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </PortalField>
      <div className="flex gap-2">
        <Button variant="neutral" size="portal" disabled={pending} onClick={onCancel}>
          Cancel
        </Button>
        <PendingButton variant="ghost" size="portal" pending={pending}>
          Create setup link
        </PendingButton>
      </div>
    </form>
  )
}

/** One-time setup link: Copy, "Shown once", expiry and Done. */
export function SetupLinkPanel({ link, onDone }: { link: StaffSetupLink; onDone: () => void }) {
  // Keyed by URL so a new link starts back at "Copy".
  const [copyResult, setCopyResult] = useState<{ url: string; ok: boolean } | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const copied = copyResult?.url === link.url && copyResult.ok
  const copyFailed = copyResult?.url === link.url && !copyResult.ok

  async function copy() {
    try {
      await navigator.clipboard.writeText(link.url)
      setCopyResult({ url: link.url, ok: true })
    } catch {
      // Clipboard blocked: select the link so it can be copied by hand.
      setCopyResult({ url: link.url, ok: false })
      input.current?.select()
    }
  }

  return (
    <div
      role="status"
      className="flex flex-col gap-2.5 rounded-[var(--radius-card)] border border-[var(--ops-accent-border)] bg-[var(--ops-accent-soft)] p-4"
    >
      <div className="flex flex-wrap items-baseline gap-1.5">
        <b className="font-semibold">Setup link</b>
        <span className="text-portal-small text-[var(--color-body)]">{link.email}</span>
      </div>
      <div className="flex min-w-0 gap-2">
        <Input
          ref={input}
          readOnly
          value={link.url}
          aria-label="Setup link"
          aria-describedby={copyFailed ? "setup-link-copy-error" : undefined}
          className={cn(portalInputClassName, "bg-[var(--color-surface-sunken)] font-mono text-[14px] text-[var(--color-label)]")}
        />
        <Button variant="ghost" size="portal" onClick={copy}>
          {copied ? <CheckIcon aria-hidden="true" /> : <CopyIcon aria-hidden="true" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      {copyFailed ? (
        <FieldError id="setup-link-copy-error" alert>
          Copy failed. Copy the selected link by hand.
        </FieldError>
      ) : null}
      <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1.5 text-portal-small text-[var(--color-body)]">
        <span className="inline-flex items-center">
          Expires {link.expires}
          <DecisionMarker tip={DECISION.setupLinkLifetime} />
        </span>
        <span className="inline-flex items-center gap-[5px] font-medium text-[var(--color-warn-fg)]">
          <EyeIcon aria-hidden="true" className="size-3.5" />
          Shown once
        </span>
        <Button variant="neutral" size="portal-sm" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  )
}
