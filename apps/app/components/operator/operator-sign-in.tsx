"use client"

import { useState, type FormEvent } from "react"

import { BrandMark } from "@/components/brand-mark"
import { Button } from "@/components/ui/button"
import { ThemeControl } from "@/components/theme-control"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { mintOperatorToken, OperatorApiError } from "@/lib/aiw/operator-client"
import type { AuthTokenResponse } from "@/lib/aiw/types"

export function OperatorSignIn({
  onSignedIn,
  onIntent,
}: {
  onSignedIn: (session: AuthTokenResponse) => void
  /** Runs when the pointer or focus enters the form. */
  onIntent?: () => void
}) {
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [pending, setPending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (pending) {
      return
    }
    setPending(true)
    setError(null)
    try {
      const minted = await mintOperatorToken({
        email: email.trim(),
        password,
      })
      // Success unmounts this form (the console switches to the dashboard), so
      // pending stays true — no reset, no retry loop.
      onSignedIn(minted)
    } catch (caught) {
      const detail =
        caught instanceof OperatorApiError
          ? caught.errorDetail
          : "Sign-in failed. Check your connection and try again."
      setError(detail)
      setPending(false)
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--ops-page-bg)] px-4 py-12 text-[var(--ops-text)]">
      <div className="flex w-full max-w-sm flex-col gap-6">
        <div className="flex items-center gap-2.5">
          <BrandMark className="size-8" />
          <div className="min-w-0 leading-tight">
            <span className="block text-[15px] font-semibold text-[var(--ops-text)]">
              AI-Ready Workforce
            </span>
            <span className="block text-[12px] text-[var(--ops-text-subtle)]">
              Operations
            </span>
          </div>
          <ThemeControl className="ml-auto" />
        </div>

        <div className="flex flex-col gap-5 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] p-6 shadow-[var(--ops-shadow-sm)]">
          <h1 className="text-[20px] font-semibold tracking-[-0.01em] text-[var(--ops-text)]">
            Sign in
          </h1>

          <form onPointerEnter={onIntent} onFocus={onIntent} onSubmit={handleSubmit} className="flex flex-col gap-4">
            <div className="flex flex-col gap-2">
              <Label htmlFor="operator-email">Email</Label>
              <Input
                id="operator-email"
                name="operator-email"
                type="email"
                autoComplete="email"
                autoCapitalize="none"
                spellCheck={false}
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                required
              />
            </div>

            <div className="flex flex-col gap-2">
              <Label htmlFor="operator-password">Password</Label>
              <Input
                id="operator-password"
                name="operator-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
              />
            </div>

            <p role="status" aria-live="polite" aria-atomic="true" className="sr-only">
              {pending ? "Signing in…" : ""}
            </p>

            {error ? (
              <p
                role="alert"
                className="text-[15px] text-[var(--ops-danger)]"
              >
                {error}
              </p>
            ) : null}

            <Button
              type="submit"
              variant="primary"
              disabled={pending || email.trim() === "" || password === ""}
              className="w-full"
            >
              {pending ? (
                <>
                  <Spinner aria-hidden="true" className="size-4" />
                  Signing in…
                </>
              ) : (
                "Sign in"
              )}
            </Button>
          </form>
        </div>
      </div>
    </main>
  )
}
