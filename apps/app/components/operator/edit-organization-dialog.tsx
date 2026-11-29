"use client"

import { useState } from "react"

import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import { SegmentedControl } from "@/components/portal/segmented-control"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import type { OrganizationStatus, OrgEntryConfig, OrgUpdateRequest } from "@/lib/aiw/types"
import { cn } from "@/lib/utils"

export interface OrganizationFields {
  name: string
  /** Null for an organization without an allowed domain (SSO). */
  emailDomain: string | null
  status: OrganizationStatus
}

export type EntryState =
  | { state: "loading" }
  | { state: "error"; message: string }
  | { state: "ready"; value: OrgEntryConfig; runs: { id: string; title: string }[] }

export interface EditOrganizationChanges {
  /** Only the changed fields; null when none changed. */
  organization: OrgUpdateRequest | null
  /** The full entry to PUT; null when it did not change. */
  entry: OrgEntryConfig | null
}

export interface EditOrganizationDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  initial: OrganizationFields
  entry: EntryState
  pending?: boolean
  /** A failed save. */
  error?: string
  onSubmit: (changes: EditOrganizationChanges) => void
}

const STATUS_OPTIONS: readonly { value: OrganizationStatus; label: string }[] = [
  { value: "active", label: "Active" },
  { value: "suspended", label: "Suspended" },
  { value: "archived", label: "Archived" },
]

// Same rule as the create dialog and the API's OrgCreateRequest validator.
const DOMAIN = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/
const NO_RUN = "none"
const ENTRY_KEYS = ["study_entry_run_id", "open_entry_run_id", "study_completion_redirect_url", "study_completion_code"] as const

/** "Edit organization" dialog on the ops organization page (mock-up 4, After B). */
export function EditOrganizationDialog({ open, onOpenChange, ...formProps }: EditOrganizationDialogProps) {
  return (
    <PortalDialog open={open} onOpenChange={onOpenChange} locked={formProps.pending}>
      <EditOrganizationForm {...formProps} />
    </PortalDialog>
  )
}

function isHttpUrl(value: string): boolean {
  try {
    return ["http:", "https:"].includes(new URL(value).protocol)
  } catch {
    return false
  }
}

function EditOrganizationForm({ initial, entry, pending = false, error, onSubmit }: Omit<EditOrganizationDialogProps, "open" | "onOpenChange">) {
  const [name, setName] = useState(initial.name)
  const [emailDomain, setEmailDomain] = useState(initial.emailDomain ?? "")
  const [status, setStatus] = useState(initial.status)
  // Null until the operator edits an entry field, so a late load still fills the form.
  const [entryDraft, setEntryDraft] = useState<OrgEntryConfig | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [errors, setErrors] = useState<{ name?: string; emailDomain?: string; redirectUrl?: string }>({})

  const loaded = entry.state === "ready" ? entry.value : null
  const current = entryDraft ?? loaded
  // What a save would send: trimmed text, and null for an empty field.
  const normalized = current && Object.fromEntries(
    ENTRY_KEYS.map((key) => [key, current[key]?.trim() || null]),
  ) as OrgEntryConfig | null
  const trimmedName = name.trim()
  const domain = emailDomain.trim().toLowerCase().replace(/^@/, "")
  const organization: OrgUpdateRequest = {
    ...(trimmedName !== initial.name ? { name: trimmedName } : {}),
    ...(domain !== (initial.emailDomain ?? "") ? { allowed_email_domain: domain } : {}),
    ...(status !== initial.status ? { status } : {}),
  }
  const changedEntryKeys = loaded && normalized ? ENTRY_KEYS.filter((key) => normalized[key] !== loaded[key]) : []
  // Qualtrics and Connect links depend on a value that is already set.
  const liveEntryChange = changedEntryKeys.some((key) => loaded?.[key] !== null)
  const changed = Object.keys(organization).length > 0 || changedEntryKeys.length > 0

  function setEntry(key: (typeof ENTRY_KEYS)[number], value: string | null) {
    if (current) setEntryDraft({ ...current, [key]: value })
  }

  function submit() {
    const next: typeof errors = {}
    if (!trimmedName) next.name = "Enter a name."
    if ("allowed_email_domain" in organization && !DOMAIN.test(domain)) next.emailDomain = "Enter a domain such as example.com."
    const redirectUrl = normalized?.study_completion_redirect_url
    if (changedEntryKeys.length > 0 && redirectUrl && !isHttpUrl(redirectUrl)) next.redirectUrl = "Enter a URL such as https://example.com/end."
    setErrors(next)
    if (Object.keys(next).length > 0) return
    onSubmit({
      organization: Object.keys(organization).length > 0 ? organization : null,
      entry: changedEntryKeys.length > 0 ? normalized : null,
    })
  }

  return (
    <PortalDialogForm
      title="Edit organization"
      locked={pending}
      onSubmit={submit}
      footer={
        <>
          <DialogCancelButton />
          <PendingButton variant="primary" size="portal" pending={pending} disabled={pending || !changed || (liveEntryChange && !confirmed)}>
            Save
          </PendingButton>
        </>
      }
    >
      <PortalField label="Name" htmlFor="eo-name">
        <Input
          id="eo-name"
          autoComplete="off"
          value={name}
          aria-invalid={errors.name ? true : undefined}
          aria-describedby={errors.name ? "eo-name-error" : undefined}
          className={portalInputClassName}
          onChange={(event) => setName(event.target.value)}
        />
        {errors.name ? <FieldError id="eo-name-error">{errors.name}</FieldError> : null}
      </PortalField>
      <PortalField label="Allowed email domain" htmlFor="eo-domain">
        <Input
          id="eo-domain"
          autoComplete="off"
          spellCheck={false}
          value={emailDomain}
          aria-invalid={errors.emailDomain ? true : undefined}
          aria-describedby={errors.emailDomain ? "eo-domain-error" : undefined}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => setEmailDomain(event.target.value)}
        />
        {errors.emailDomain ? <FieldError id="eo-domain-error">{errors.emailDomain}</FieldError> : null}
      </PortalField>
      <div className="flex min-w-0 flex-col items-start gap-1.5">
        <span className="text-portal-small font-medium text-[var(--color-label)]">Status</span>
        <SegmentedControl label="Status" options={STATUS_OPTIONS} value={status} onValueChange={setStatus} />
      </div>
      <section aria-labelledby="eo-entry-heading" className="flex flex-col gap-[18px] border-t border-[var(--color-border-default)] pt-[18px]">
        <h3 id="eo-entry-heading" className="m-0 text-portal-body font-semibold text-[var(--color-heading)]">
          Entry
        </h3>
        {entry.state === "loading" ? (
          <div role="status" className="flex justify-center py-6">
            <Spinner aria-label="Loading entry settings" className="size-5" />
          </div>
        ) : entry.state === "error" ? (
          <FieldError alert>{entry.message}</FieldError>
        ) : current ? (
          <>
            <RunSelect id="eo-study-run" label="Study entry run" runs={entry.runs} value={current.study_entry_run_id}
              onChange={(value) => setEntry("study_entry_run_id", value)} />
            <RunSelect id="eo-open-run" label="Open entry run" runs={entry.runs} value={current.open_entry_run_id}
              onChange={(value) => setEntry("open_entry_run_id", value)} />
            <PortalField label="Completion redirect URL" htmlFor="eo-redirect">
              <Input
                id="eo-redirect"
                type="url"
                autoComplete="off"
                spellCheck={false}
                value={current.study_completion_redirect_url ?? ""}
                aria-invalid={errors.redirectUrl ? true : undefined}
                aria-describedby={errors.redirectUrl ? "eo-redirect-error" : undefined}
                className={cn(portalInputClassName, "font-mono")}
                onChange={(event) => setEntry("study_completion_redirect_url", event.target.value)}
              />
              {errors.redirectUrl ? <FieldError id="eo-redirect-error">{errors.redirectUrl}</FieldError> : null}
            </PortalField>
            <PortalField label="Completion code" htmlFor="eo-code">
              <Input
                id="eo-code"
                autoComplete="off"
                spellCheck={false}
                maxLength={255}
                value={current.study_completion_code ?? ""}
                className={cn(portalInputClassName, "font-mono")}
                onChange={(event) => setEntry("study_completion_code", event.target.value)}
              />
            </PortalField>
            {liveEntryChange ? (
              <label className="flex cursor-pointer items-start gap-2.5 text-portal-small text-[var(--color-label)]">
                <Checkbox className="mt-0.5" checked={confirmed} onCheckedChange={(next) => setConfirmed(next === true)} />
                Change the live entry. Qualtrics and Connect links use it.
              </label>
            ) : null}
          </>
        ) : null}
      </section>
      {error ? <FieldError alert>{error}</FieldError> : null}
    </PortalDialogForm>
  )
}

function RunSelect({
  id,
  label,
  runs,
  value,
  onChange,
}: {
  id: string
  label: string
  runs: { id: string; title: string }[]
  value: string | null
  onChange: (value: string | null) => void
}) {
  // A configured run missing from the list still shows, by its id.
  const items = [
    { value: NO_RUN, label: "None" },
    ...runs.map((run) => ({ value: run.id, label: run.title })),
    ...(value && !runs.some((run) => run.id === value) ? [{ value, label: value }] : []),
  ]
  return (
    <PortalField label={label} htmlFor={id}>
      <Select value={value ?? NO_RUN} items={items} onValueChange={(next) => onChange(next === NO_RUN ? null : (next as string))}>
        <SelectTrigger id={id} size="portal" className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </PortalField>
  )
}
