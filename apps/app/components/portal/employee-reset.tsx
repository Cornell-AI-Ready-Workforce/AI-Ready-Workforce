"use client"

import { useRef, useState, type FormEvent } from "react"

import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import { formatLocalDateTime } from "@/components/portal/portal-format"
import { PortalSection, RuledBlock, SectionTitle } from "@/components/portal/portal-page"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { DialogDescription } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import type { EmployeeResetRequest, EmployeeResetResponse } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

// Every text of the employee reset, so a wording change touches one place.
const TEXT = {
  section: "Employees",
  email: "Employee email",
  reset: "Reset task",
  invalidEmail: "Enter a work email.",
  notFound: "No first task found for this email.",
  started: "This employee already started the task.",
  refused: "This task cannot be reset. Contact AI-Ready Workforce.",
  confirmTitle: "Reset this task?",
  confirmBody: (end: string) => `The same link works again until ${end}.`,
  reason: "Reason (optional)",
  reasons: { none: "None", link_expired: "Link expired", could_not_start: "Could not start", other: "Other" },
  done: "Task reset. Ask the employee to open the same link.",
  dismiss: "Done",
}

type Reason = keyof typeof TEXT.reasons

const REASON_ITEMS = (Object.keys(TEXT.reasons) as Reason[]).map((value) => ({ value, label: TEXT.reasons[value] }))

export interface EmployeeResetFailure {
  /** HTTP status of the BFF response; 0 when none arrived. */
  status: number
  /** BFF error code; empty when no response arrived. */
  code: string
  /** What the page shows for a failure the reset has no text for. */
  message: string
}

export interface EmployeeResetProps {
  /** Checks the task with `dry_run`; otherwise resets it. */
  onReset: (input: EmployeeResetRequest) => Promise<EmployeeResetResponse>
  describeFailure: (error: unknown) => EmployeeResetFailure
}

type Notice = { kind: "field" | "request"; message: string } | { kind: "done" }

interface Confirm {
  open: boolean
  /** The checked email, which the write sends again. */
  email: string
  expiresAt: string
  pending: boolean
  error: string | null
}

/** The message that belongs to the email field: a refused reset or an invalid email. Null for any other failure. */
function fieldMessage({ status, code }: EmployeeResetFailure): string | null {
  if (code === "employee_task_not_found") return TEXT.notFound
  if (code === "employee_task_started") return TEXT.started
  if (status === 409) return TEXT.refused
  if (status === 422) return TEXT.invalidEmail
  return null
}

/** Team page section around the reset; the operator page has its own Employees section. */
export function EmployeeResetSection(props: EmployeeResetProps) {
  return (
    <PortalSection labelledBy="employee-reset-heading">
      <SectionTitle id="employee-reset-heading">{TEXT.section}</SectionTitle>
      <EmployeeReset {...props} />
    </PortalSection>
  )
}

/** Resets an employee's first task: the email field runs the check, and the dialog confirms the write. */
export function EmployeeReset({ onReset, describeFailure }: EmployeeResetProps) {
  const [email, setEmail] = useState("")
  const [checking, setChecking] = useState(false)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [confirm, setConfirm] = useState<Confirm>({ open: false, email: "", expiresAt: "", pending: false, error: null })
  const scrolledNotice = useRef<Notice | null>(null)
  const fieldError = notice?.kind === "field" ? notice.message : null

  // On the operator page a notice is the last content, so it can open below the window.
  // A kept page attaches its refs again when it returns, so each notice scrolls only once.
  function showNotice(node: HTMLElement | null) {
    if (!node || scrolledNotice.current === notice) return
    scrolledNotice.current = notice
    node.scrollIntoView({ block: "nearest" })
  }

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (checking) return
    setChecking(true)
    setNotice(null)
    try {
      const { expires_at } = await onReset({ email, dry_run: true })
      setConfirm({ open: true, email, expiresAt: expires_at, pending: false, error: null })
    } catch (error) {
      const failure = describeFailure(error)
      const message = fieldMessage(failure)
      setNotice(message ? { kind: "field", message } : { kind: "request", message: failure.message })
    }
    setChecking(false)
  }

  async function write(reason: Reason) {
    setConfirm((current) => ({ ...current, pending: true, error: null }))
    try {
      await onReset({ email: confirm.email, dry_run: false, ...(reason === "none" ? {} : { reason }) })
      setConfirm((current) => ({ ...current, open: false, pending: false }))
      setEmail("")
      setNotice({ kind: "done" })
    } catch (error) {
      const failure = describeFailure(error)
      const message = fieldMessage(failure)
      // The write checks again, so it can refuse a task that passed the check.
      // Any other failure keeps the dialog open, and a second reset is safe.
      setConfirm((current) => ({ ...current, open: message === null, pending: false, error: message ? null : failure.message }))
      if (message) setNotice({ kind: "field", message })
    }
  }

  return (
    <RuledBlock padded>
      <div className="flex flex-col gap-3.5">
        <form noValidate onSubmit={check}>
          <PortalField label={TEXT.email} htmlFor="employee-reset-email">
            <div className="flex items-center gap-2.5">
              <Input
                id="employee-reset-email"
                type="email"
                autoComplete="off"
                value={email}
                readOnly={checking}
                aria-invalid={fieldError ? true : undefined}
                aria-describedby={fieldError ? "employee-reset-error" : undefined}
                className={cn(portalInputClassName, "max-w-[420px]")}
                onChange={(event) => {
                  setEmail(event.target.value)
                  setNotice(null)
                }}
              />
              {/* Focusable while it runs, so focus returns here when the dialog closes. */}
              <PendingButton variant="neutral" size="portal" pending={checking} focusableWhenDisabled>
                {TEXT.reset}
              </PendingButton>
            </div>
            {fieldError ? (
              <div ref={showNotice}>
                <FieldError id="employee-reset-error" alert>
                  {fieldError}
                </FieldError>
              </div>
            ) : null}
          </PortalField>
        </form>
        {notice?.kind === "request" ? (
          <Alert ref={showNotice} className="max-w-xl">
            <AlertDescription>{notice.message}</AlertDescription>
          </Alert>
        ) : null}
        {notice?.kind === "done" ? (
          <div
            ref={showNotice}
            role="status"
            className="flex flex-wrap items-center justify-between gap-2.5 rounded-[var(--radius-card)] border border-[var(--ops-accent-border)] bg-[var(--ops-accent-soft)] p-4"
          >
            {TEXT.done}
            <Button variant="neutral" size="portal-sm" onClick={() => setNotice(null)}>
              {TEXT.dismiss}
            </Button>
          </div>
        ) : null}
      </div>
      <PortalDialog
        open={confirm.open}
        onOpenChange={(open) => setConfirm((current) => ({ ...current, open }))}
        locked={confirm.pending}
      >
        <ConfirmForm confirm={confirm} onConfirm={(reason) => void write(reason)} />
      </PortalDialog>
    </RuledBlock>
  )
}

function ConfirmForm({ confirm, onConfirm }: { confirm: Confirm; onConfirm: (reason: Reason) => void }) {
  const [reason, setReason] = useState<Reason>("none")
  return (
    <PortalDialogForm
      title={TEXT.confirmTitle}
      locked={confirm.pending}
      onSubmit={() => onConfirm(reason)}
      footer={
        <>
          <DialogCancelButton />
          <PendingButton variant="primary" size="portal" pending={confirm.pending}>
            {TEXT.reset}
          </PendingButton>
        </>
      }
    >
      <DialogDescription className="m-0 text-portal-body text-[var(--color-heading)]">
        {TEXT.confirmBody(formatLocalDateTime(confirm.expiresAt))}
      </DialogDescription>
      <PortalField label={TEXT.reason} htmlFor="employee-reset-reason">
        <Select
          items={REASON_ITEMS}
          value={reason}
          onValueChange={(value) => {
            if (value) setReason(value)
          }}
        >
          <SelectTrigger id="employee-reset-reason" size="portal" className="w-full text-portal-body">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {REASON_ITEMS.map((item) => (
              <SelectItem key={item.value} value={item.value}>
                {item.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </PortalField>
      {confirm.error ? <FieldError alert>{confirm.error}</FieldError> : null}
    </PortalDialogForm>
  )
}
