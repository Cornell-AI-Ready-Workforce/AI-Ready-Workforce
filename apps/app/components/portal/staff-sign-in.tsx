"use client"

import { useState } from "react"

import { SetPasswordCard, SetupLinkExpiredCard, SignInCard, type SetPasswordErrors, type SignInErrors } from "@/components/portal/portal-auth"
import { PortalRequestError, portalErrorMessage, portalRequest } from "@/lib/portal-client"

// Org-host sign-in and account setup: WS23 mock copy for field errors, the
// portal BFF for the requests. Success lands on the dashboard.

type FormState<E> = { errors: E; formError?: string; pending: boolean }

export function StaffSignIn({ orgName, emailDomain }: { orgName: string; emailDomain: string | null }) {
  const [state, setState] = useState<FormState<SignInErrors>>({ errors: {}, pending: false })

  async function submit({ email, password }: { email: string; password: string }) {
    const errors: SignInErrors = {}
    if (emailDomain && !email.endsWith(`@${emailDomain}`)) errors.email = `Use your @${emailDomain} email.`
    if (!password) errors.password = "Enter your password."
    if (errors.email || errors.password) {
      setState({ errors, pending: false })
      return
    }
    setState({ errors: {}, pending: true })
    try {
      await portalRequest("/api/staff-auth/sign-in", { method: "POST", body: { email, password } })
      // A full load, so no page Activity kept (this form's password included) outlives the sign-in.
      window.location.replace("/dashboard")
    } catch (error) {
      if (error instanceof PortalRequestError && error.status === 401) {
        setState({ errors: { password: "Email or password is incorrect." }, pending: false })
      } else {
        setState({ errors: {}, formError: portalErrorMessage(error), pending: false })
      }
    }
  }

  return <SignInCard orgName={orgName} errors={state.errors} formError={state.formError} pending={state.pending} onSubmit={submit} />
}

export function StaffSetup({ orgName, email, token }: { orgName: string; email: string; token: string }) {
  const [state, setState] = useState<FormState<SetPasswordErrors>>({ errors: {}, pending: false })
  const [expired, setExpired] = useState(false)

  async function submit({ password, confirm }: { password: string; confirm: string }) {
    if (password.length < 15) {
      setState({ errors: { password: "Use at least 15 characters." }, pending: false })
      return
    }
    if (password !== confirm) {
      setState({ errors: { confirm: "Passwords do not match." }, pending: false })
      return
    }
    setState({ errors: {}, pending: true })
    try {
      await portalRequest("/api/staff-auth/setup/complete", {
        method: "POST",
        body: { token, password, password_confirmation: confirm },
      })
      // A full load, so no page Activity kept (this form's password included) outlives the sign-in.
      window.location.replace("/dashboard")
    } catch (error) {
      if (error instanceof PortalRequestError && error.status === 410) {
        setExpired(true)
      } else {
        setState({ errors: {}, formError: portalErrorMessage(error), pending: false })
      }
    }
  }

  if (expired) return <SetupLinkExpiredCard orgName={orgName} />
  return (
    <SetPasswordCard
      orgName={orgName}
      email={email}
      errors={state.errors}
      formError={state.formError}
      pending={state.pending}
      onSubmit={submit}
    />
  )
}
