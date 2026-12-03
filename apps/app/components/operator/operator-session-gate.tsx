"use client"

import { useState, type ReactNode } from "react"
import { useQueryClient } from "@tanstack/react-query"

import { OperatorSignIn } from "@/components/operator/operator-sign-in"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { useMountEffect } from "@/hooks/use-mount-effect"
import {
  clearStoredOperatorSession,
  OPERATOR_QUERY_KEY,
  readStoredOperatorSession,
  storeOperatorSession,
} from "@/lib/aiw/operator-client"
import type { AuthTokenResponse } from "@/lib/aiw/types"

type GateSession =
  | { status: "hydrating" }
  | { status: "signed_out" }
  | { status: "expired" }
  | { status: "invalid" }
  | { status: "active"; token: string; expiresAt: string }

function SessionEnded({
  status,
  onSignIn,
}: {
  status: "expired" | "invalid"
  onSignIn: () => void
}) {
  const message =
    status === "expired"
      ? "Your operator session has expired."
      : "Your operator session is invalid."
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--ops-page-bg)] px-4 text-[var(--ops-text)]">
      <div
        role="alert"
        className="flex w-full max-w-sm flex-col gap-4 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] p-6 text-center shadow-[var(--ops-shadow-sm)]"
      >
        <p className="text-[17px] font-light text-[var(--ops-text)]">{message}</p>
        <Button variant="primary" className="w-full" onClick={onSignIn}>
          Sign in again
        </Button>
      </div>
    </main>
  )
}

/** The full-page loading state while the session or the console code loads. */
export function OperatorConsoleLoading() {
  return (
    <main
      role="status"
      className="flex min-h-screen items-center justify-center bg-[var(--ops-page-bg)]"
    >
      <Spinner aria-label="Loading operator console" className="size-5" />
    </main>
  )
}

export interface ActiveOperatorSession {
  token: string
  expiresAt: string
  /** Clear the stored token and every operator query. */
  onSessionExpired: () => void
  onSignOut: () => void
}

/**
 * Operator session boundary: hydrates the sessionStorage token once, shows
 * sign-in or session-ended states, and purges operator queries on every exit.
 */
export function OperatorSessionGate({
  children,
  preloadScreen,
}: {
  children: (session: ActiveOperatorSession) => ReactNode
  /**
   * Starts the signed-in screen's download: when the stored session is
   * active, and when the pointer or focus enters the sign-in form.
   */
  preloadScreen?: () => void
}) {
  const queryClient = useQueryClient()
  const [session, setSession] = useState<GateSession>({ status: "hydrating" })

  useMountEffect(() => {
    const stored = readStoredOperatorSession()
    if (stored.status === "active") {
      preloadScreen?.()
    } else {
      void queryClient.cancelQueries({ queryKey: OPERATOR_QUERY_KEY })
      queryClient.removeQueries({ queryKey: OPERATOR_QUERY_KEY })
    }
    setSession(stored)
  })

  function purgeOperatorData(): void {
    void queryClient.cancelQueries({ queryKey: OPERATOR_QUERY_KEY })
    queryClient.removeQueries({ queryKey: OPERATOR_QUERY_KEY })
  }

  function endSession(status: "expired" | "signed_out"): void {
    clearStoredOperatorSession()
    purgeOperatorData()
    setSession({ status })
  }

  if (session.status === "hydrating") return <OperatorConsoleLoading />

  if (session.status === "expired" || session.status === "invalid") {
    return (
      <SessionEnded
        status={session.status}
        onSignIn={() => {
          clearStoredOperatorSession()
          purgeOperatorData()
          setSession({ status: "signed_out" })
        }}
      />
    )
  }

  if (session.status === "signed_out") {
    return (
      <OperatorSignIn
        onIntent={preloadScreen}
        onSignedIn={(minted: AuthTokenResponse) => {
          storeOperatorSession(minted)
          purgeOperatorData()
          setSession({
            status: "active",
            token: minted.access_token,
            expiresAt: minted.expires_at,
          })
        }}
      />
    )
  }

  return (
    <>
      {children({
        token: session.token,
        expiresAt: session.expiresAt,
        onSessionExpired: () => endSession("expired"),
        onSignOut: () => {
          endSession("signed_out")
          // A full load drops the operator pages Activity kept (staff lists, setup links).
          window.location.replace("/operator")
        },
      })}
    </>
  )
}
