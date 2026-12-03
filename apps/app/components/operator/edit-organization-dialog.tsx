"use client"

import { type ComponentProps, useState } from "react"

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

type EntryKey = (typeof ENTRY_KEYS)[number]
type FormErrors = { name?: string; emailDomain?: string; redirectUrl?: string }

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

// Only the changed organization fields; null when none changed.
function organizationChange(initial: OrganizationFields, name: string, domain: string, status: OrganizationStatus): OrgUpdateRequest | null {
  const change: OrgUpdateRequest = {
    ...(name !== initial.name ? { name } : {}),
    ...(domain !== (initial.emailDomain ?? "") ? { allowed_email_domain: domain } : {}),
    ...(status !== initial.status ? { status } : {}),
  }
  return Object.keys(change).length > 0 ? change : null
}

// The entry a save would send (trimmed text, and null for an empty field), or
// null when every value equals the loaded one. Qualtrics and Connect links
// depend on a value that is already set, so changing one is a live change.
function entryChange(loaded: OrgEntryConfig, current: OrgEntryConfig): { value: OrgEntryConfig; live: boolean } | null {
  const value = Object.fromEntries(ENTRY_KEYS.map((key) => [key, current[key]?.trim() || null])) as OrgEntryConfig
  const changedKeys = ENTRY_KEYS.filter((key) => value[key] !== loaded[key])
  return changedKeys.length > 0 ? { value, live: changedKeys.some((key) => loaded[key] !== null) } : null
}

function fieldErrors(name: string, domain: string, changes: EditOrganizationChanges): FormErrors {
  const errors: FormErrors = {}
  if (!name) errors.name = "Enter a name."
  if (changes.organization && "allowed_email_domain" in changes.organization && !DOMAIN.test(domain)) errors.emailDomain = "Enter a domain such as example.com."
  const redirectUrl = changes.entry?.study_completion_redirect_url
  if (redirectUrl && !isHttpUrl(redirectUrl)) errors.redirectUrl = "Enter a URL such as https://example.com/end."
  return errors
}

function EditOrganizationForm({ initial, entry, pending = false, error, onSubmit }: Omit<EditOrganizationDialogProps, "open" | "onOpenChange">) {
  const [name, setName] = useState(initial.name)
  const [emailDomain, setEmailDomain] = useState(initial.emailDomain ?? "")
  const [status, setStatus] = useState(initial.status)
  // Null until the operator edits an entry field, so a late load still fills the form.
  const [entryDraft, setEntryDraft] = useState<OrgEntryConfig | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [errors, setErrors] = useState<FormErrors>({})

  const loaded = entry.state === "ready" ? entry.value : null
  const current = entryDraft ?? loaded
  const trimmedName = name.trim()
  const domain = emailDomain.trim().toLowerCase().replace(/^@/, "")
  const entryUpdate = loaded && current ? entryChange(loaded, current) : null
  const changes: EditOrganizationChanges = {
    organization: organizationChange(initial, trimmedName, domain, status),
    entry: entryUpdate?.value ?? null,
  }
  const liveEntryChange = entryUpdate?.live ?? false
  const saveBlocked = (!changes.organization && !changes.entry) || (liveEntryChange && !confirmed)

  function setEntry(key: EntryKey, value: string | null) {
    if (current) setEntryDraft({ ...current, [key]: value })
  }

  function submit() {
    const next = fieldErrors(trimmedName, domain, changes)
    setErrors(next)
    if (Object.keys(next).length === 0) onSubmit(changes)
  }

  return (
    <PortalDialogForm
      title="Edit organization"
      locked={pending}
      onSubmit={submit}
      footer={
        <>
          <DialogCancelButton />
          <PendingButton variant="primary" size="portal" pending={pending} disabled={pending || saveBlocked}>
            Save
          </PendingButton>
        </>
      }
    >
      <PortalField label="Name" htmlFor="eo-name">
        <InputWithError
          id="eo-name"
          error={errors.name}
          autoComplete="off"
          value={name}
          className={portalInputClassName}
          onChange={(event) => setName(event.target.value)}
        />
      </PortalField>
      <PortalField label="Allowed email domain" htmlFor="eo-domain">
        <InputWithError
          id="eo-domain"
          error={errors.emailDomain}
          autoComplete="off"
          spellCheck={false}
          value={emailDomain}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => setEmailDomain(event.target.value)}
        />
      </PortalField>
      <div className="flex min-w-0 flex-col items-start gap-1.5">
        <span className="text-portal-small font-medium text-[var(--color-label)]">Status</span>
        <SegmentedControl label="Status" options={STATUS_OPTIONS} value={status} onValueChange={setStatus} />
      </div>
      <EntrySection
        entry={entry}
        current={current}
        redirectError={errors.redirectUrl}
        liveEntryChange={liveEntryChange}
        confirmed={confirmed}
        onConfirmedChange={setConfirmed}
        onEntryChange={setEntry}
      />
      {error ? <FieldError alert>{error}</FieldError> : null}
    </PortalDialogForm>
  )
}

// An input with its inline error. The error's id is the input's id plus "-error".
function InputWithError({ id, error, ...props }: ComponentProps<typeof Input> & { id: string; error?: string }) {
  const errorId = `${id}-error`
  return (
    <>
      <Input id={id} aria-invalid={error ? true : undefined} aria-describedby={error ? errorId : undefined} {...props} />
      {error ? <FieldError id={errorId}>{error}</FieldError> : null}
    </>
  )
}

type EntryFieldsProps = {
  runs: { id: string; title: string }[]
  /** The operator's draft, else the loaded entry. */
  current: OrgEntryConfig
  redirectError?: string
  liveEntryChange: boolean
  confirmed: boolean
  onConfirmedChange: (confirmed: boolean) => void
  onEntryChange: (key: EntryKey, value: string | null) => void
}

// The Entry section: the load state, or the entry fields once it is ready.
function EntrySection({ entry, current, ...fieldProps }: Omit<EntryFieldsProps, "runs" | "current"> & { entry: EntryState; current: OrgEntryConfig | null }) {
  return (
    <section aria-labelledby="eo-entry-heading" className="flex flex-col gap-[18px] border-t border-[var(--color-border-default)] pt-[18px]">
      <h3 id="eo-entry-heading" className="m-0 text-portal-body font-semibold text-[var(--color-heading)]">
        Entry
      </h3>
      {entry.state === "loading" ? (
        <div role="status" className="flex justify-center py-6">
          <Spinner aria-label="Loading entry settings" className="size-5" />
        </div>
      ) : null}
      {entry.state === "error" ? <FieldError alert>{entry.message}</FieldError> : null}
      {entry.state === "ready" && current ? <EntryFields runs={entry.runs} current={current} {...fieldProps} /> : null}
    </section>
  )
}

function EntryFields({ runs, current, redirectError, liveEntryChange, confirmed, onConfirmedChange, onEntryChange }: EntryFieldsProps) {
  return (
    <>
      <RunSelect id="eo-study-run" label="Study entry run" runs={runs} value={current.study_entry_run_id}
        onChange={(value) => onEntryChange("study_entry_run_id", value)} />
      <RunSelect id="eo-open-run" label="Open entry run" runs={runs} value={current.open_entry_run_id}
        onChange={(value) => onEntryChange("open_entry_run_id", value)} />
      <PortalField label="Completion redirect URL" htmlFor="eo-redirect">
        <InputWithError
          id="eo-redirect"
          error={redirectError}
          type="url"
          autoComplete="off"
          spellCheck={false}
          value={current.study_completion_redirect_url ?? ""}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => onEntryChange("study_completion_redirect_url", event.target.value)}
        />
      </PortalField>
      <PortalField label="Completion code" htmlFor="eo-code">
        <Input
          id="eo-code"
          autoComplete="off"
          spellCheck={false}
          maxLength={255}
          value={current.study_completion_code ?? ""}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => onEntryChange("study_completion_code", event.target.value)}
        />
      </PortalField>
      {liveEntryChange ? (
        <label className="flex cursor-pointer items-start gap-2.5 text-portal-small text-[var(--color-label)]">
          <Checkbox className="mt-0.5" checked={confirmed} onCheckedChange={(next) => onConfirmedChange(next === true)} />
          Change the live entry. Qualtrics and Connect links use it.
        </label>
      ) : null}
    </>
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
