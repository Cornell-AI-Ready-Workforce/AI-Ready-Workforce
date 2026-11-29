"use client"

import { useState, type FormEvent, type ReactNode } from "react"
import { LockIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

// Employer auth screens (WS23 round-3 mock): a 420 px column with the org
// lockup above a bordered card.

function AuthLayout({ orgName, alert = false, children }: { orgName: string; alert?: boolean; children: ReactNode }) {
  return (
    <div className="flex min-h-dvh items-start justify-center bg-[var(--color-canvas)] px-4 py-[72px] max-[760px]:py-10">
      <div className="flex w-[min(420px,100%)] flex-col gap-[22px]">
        <div className="flex items-center gap-2.5">
          <BrandMark className="size-[34px] rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)]" />
          <b className="text-[18px] font-semibold text-[var(--color-heading)]">{orgName}</b>
        </div>
        <Card size="portal" role={alert ? "alert" : undefined}>
          {children}
        </Card>
      </div>
    </div>
  )
}

function AuthTitle({ children }: { children: ReactNode }) {
  return (
    <h1 className="m-0 flex items-center text-[25px] font-semibold tracking-[-0.01em] text-[var(--color-heading)]">
      {children}
    </h1>
  )
}

function Note({ status = false, children }: { status?: boolean; children: ReactNode }) {
  return (
    <p role={status ? "status" : undefined} className="m-0 text-portal-small text-[var(--color-body)]">
      {children}
    </p>
  )
}

function inputProps(error: string | undefined, errorId: string) {
  return {
    "aria-invalid": error ? true : undefined,
    "aria-describedby": error ? errorId : undefined,
    className: portalInputClassName,
  }
}

export interface SignInErrors {
  email?: string
  password?: string
}

export interface SignInCardProps {
  orgName: string
  errors?: SignInErrors
  /** Failure not tied to a field (rate limit, service down). */
  formError?: string
  pending?: boolean
  onSubmit: (input: { email: string; password: string }) => void
}

/** Employer sign-in; "Forgot password?" reveals the ask-your-admin note. */
export function SignInCard({ orgName, errors = {}, formError, pending = false, onSubmit }: SignInCardProps) {
  const [forgot, setForgot] = useState(false)

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const data = new FormData(event.currentTarget)
    onSubmit({
      email: String(data.get("email") ?? "").trim().toLowerCase(),
      password: String(data.get("password") ?? ""),
    })
  }

  return (
    <AuthLayout orgName={orgName}>
      <AuthTitle>Sign in</AuthTitle>
      <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-3.5">
        <PortalField label="Work email" htmlFor="si-email">
          <Input id="si-email" name="email" type="email" autoComplete="username" {...inputProps(errors.email, "si-email-error")} />
          {errors.email ? <FieldError id="si-email-error">{errors.email}</FieldError> : null}
        </PortalField>
        <PortalField label="Password" htmlFor="si-password">
          <Input
            id="si-password"
            name="password"
            type="password"
            autoComplete="current-password"
            {...inputProps(errors.password, "si-password-error")}
          />
          {errors.password ? <FieldError id="si-password-error">{errors.password}</FieldError> : null}
        </PortalField>
        {formError ? <FieldError alert>{formError}</FieldError> : null}
        <PendingButton variant="primary" size="portal" className="w-full" pending={pending}>
          Sign in
        </PendingButton>
      </form>
      <div>
        {forgot ? (
          <Note status>Ask your {orgName} org admin for a new setup link.</Note>
        ) : (
          <Button
            variant="quiet"
            className="h-auto border-0 p-0 text-portal-small text-[var(--color-accent)] underline underline-offset-[3px] hover:bg-transparent hover:text-[var(--color-accent)]"
            onClick={() => setForgot(true)}
          >
            Forgot password?
          </Button>
        )}
      </div>
    </AuthLayout>
  )
}

export interface SetPasswordErrors {
  password?: string
  confirm?: string
}

export interface SetPasswordCardProps {
  orgName: string
  email: string
  errors?: SetPasswordErrors
  /** Failure not tied to a field (rate limit, service down). */
  formError?: string
  pending?: boolean
  onSubmit: (input: { password: string; confirm: string }) => void
}

/** Account setup from a one-time setup link. */
export function SetPasswordCard({ orgName, email, errors = {}, formError, pending = false, onSubmit }: SetPasswordCardProps) {
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) return
    const data = new FormData(event.currentTarget)
    onSubmit({ password: String(data.get("password") ?? ""), confirm: String(data.get("confirm") ?? "") })
  }

  return (
    <AuthLayout orgName={orgName}>
      <AuthTitle>Set your password</AuthTitle>
      <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-3.5">
        <PortalField label="Work email" htmlFor="su-email">
          <div className="relative">
            <Input
              id="su-email"
              readOnly
              value={email}
              className={cn(portalInputClassName, "bg-[var(--color-surface-sunken)] text-[var(--color-label)]")}
            />
            <LockIcon
              aria-hidden="true"
              className="absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-[var(--color-body)]"
            />
          </div>
        </PortalField>
        <PortalField label="New password" htmlFor="su-password">
          <Input
            id="su-password"
            name="password"
            type="password"
            autoComplete="new-password"
            {...inputProps(errors.password, "su-password-error")}
          />
          {errors.password ? <FieldError id="su-password-error">{errors.password}</FieldError> : null}
        </PortalField>
        <PortalField label="Confirm password" htmlFor="su-confirm">
          <Input
            id="su-confirm"
            name="confirm"
            type="password"
            autoComplete="new-password"
            {...inputProps(errors.confirm, "su-confirm-error")}
          />
          {errors.confirm ? <FieldError id="su-confirm-error">{errors.confirm}</FieldError> : null}
        </PortalField>
        {formError ? <FieldError alert>{formError}</FieldError> : null}
        <PendingButton variant="primary" size="portal" className="w-full" pending={pending}>
          Save password
        </PendingButton>
      </form>
    </AuthLayout>
  )
}

/** Setup link past its lifetime. */
export function SetupLinkExpiredCard({ orgName }: { orgName: string }) {
  return (
    <AuthLayout orgName={orgName} alert>
      <AuthTitle>Setup link expired</AuthTitle>
      <Note>Ask your {orgName} org admin for a new setup link.</Note>
    </AuthLayout>
  )
}
