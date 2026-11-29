"use client"

import { useRef, useState } from "react"

import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

export interface CreateOrganizationInput {
  name: string
  slug: string
  emailDomain: string
}

export interface CreateOrganizationErrors {
  name?: string
  slug?: string
  emailDomain?: string
}

export interface CreateOrganizationDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Base host the slug is prefixed to, e.g. "ai-ready-workforce.ai.cornell.edu". */
  baseHost: string
  errors?: CreateOrganizationErrors
  /** A failure that belongs to no single field. */
  formError?: string
  pending?: boolean
  onSubmit: (input: CreateOrganizationInput) => void
}

/** Create organization dialog (Flow 3: no scenario field). */
export function CreateOrganizationDialog({ open, onOpenChange, ...formProps }: CreateOrganizationDialogProps) {
  return (
    <PortalDialog open={open} onOpenChange={onOpenChange} locked={formProps.pending}>
      <CreateOrganizationForm {...formProps} />
    </PortalDialog>
  )
}

// The slug follows the name until the operator edits the slug itself.
function slugFromName(name: string): string {
  return name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 32)
}

function CreateOrganizationForm({
  baseHost,
  errors = {},
  formError,
  pending = false,
  onSubmit,
}: Omit<CreateOrganizationDialogProps, "open" | "onOpenChange">) {
  const [name, setName] = useState("")
  const [slug, setSlug] = useState("")
  // Read only in handlers; it never changes what renders.
  const slugEdited = useRef(false)
  const [emailDomain, setEmailDomain] = useState("")

  return (
    <PortalDialogForm
      title="Create organization"
      locked={pending}
      onSubmit={() =>
        onSubmit({
          name: name.trim(),
          slug: slug.trim(),
          emailDomain: emailDomain.trim().toLowerCase().replace(/^@/, ""),
        })
      }
      footer={
        <>
          <DialogCancelButton />
          <PendingButton variant="primary" size="portal" pending={pending}>
            Create organization
          </PendingButton>
        </>
      }
    >
      <PortalField label="Name" htmlFor="co-name">
        <Input
          id="co-name"
          autoComplete="off"
          value={name}
          aria-invalid={errors.name ? true : undefined}
          aria-describedby={errors.name ? "co-name-error" : undefined}
          className={portalInputClassName}
          onChange={(event) => {
            setName(event.target.value)
            if (!slugEdited.current) setSlug(slugFromName(event.target.value))
          }}
        />
        {errors.name ? <FieldError id="co-name-error">{errors.name}</FieldError> : null}
      </PortalField>
      <PortalField label="Slug" htmlFor="co-slug">
        <Input
          id="co-slug"
          autoComplete="off"
          spellCheck={false}
          value={slug}
          aria-invalid={errors.slug ? true : undefined}
          aria-describedby={errors.slug ? "co-slug-error" : undefined}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => {
            setSlug(event.target.value)
            slugEdited.current = true
          }}
        />
        {errors.slug ? <FieldError id="co-slug-error">{errors.slug}</FieldError> : null}
        <div
          aria-live="polite"
          className="rounded-[var(--radius-control)] border border-dashed border-[var(--color-border-strong)] bg-[var(--color-surface-sunken)] px-2.5 py-2 font-mono text-[14px] [overflow-wrap:anywhere] text-[var(--color-label)]"
        >
          <em className="font-medium text-[var(--color-accent)] not-italic">{slug || "slug"}</em>.{baseHost}
        </div>
      </PortalField>
      <PortalField label="Allowed email domain" htmlFor="co-domain">
        <Input
          id="co-domain"
          autoComplete="off"
          spellCheck={false}
          placeholder="example.com"
          value={emailDomain}
          aria-invalid={errors.emailDomain ? true : undefined}
          aria-describedby={errors.emailDomain ? "co-domain-error" : undefined}
          className={cn(portalInputClassName, "font-mono")}
          onChange={(event) => setEmailDomain(event.target.value)}
        />
        {errors.emailDomain ? <FieldError id="co-domain-error">{errors.emailDomain}</FieldError> : null}
      </PortalField>
      {formError ? <FieldError alert>{formError}</FieldError> : null}
    </PortalDialogForm>
  )
}
