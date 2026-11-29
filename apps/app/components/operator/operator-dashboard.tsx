"use client"

import Link from "next/link"
import { useQuery } from "@tanstack/react-query"

import { BrandMark } from "@/components/brand-mark"
import { OperatorOrganizationDetail } from "@/components/operator/operator-organization-detail"
import { ThemeControl } from "@/components/theme-control"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { useOperatorSessionExpiry } from "@/hooks/use-operator-session-expiry"
import { fetchOperatorSession, OperatorApiError, OPERATOR_QUERY_KEY } from "@/lib/aiw/operator-client"
import type { OperatorSession } from "@/lib/aiw/types"

const ACTOR_TYPE_LABEL: Record<string, string> = {
  platform_operator: "Platform operator",
}

function isUnauthorized(error: unknown): boolean {
  return error instanceof OperatorApiError && error.status === 401
}

function errorDetail(error: unknown): string {
  if (error instanceof OperatorApiError) {
    return error.errorDetail
  }
  return "Could not reach the operator API. Check your connection and try again."
}

function initialsFor(subject: string): string {
  const cleaned = subject.trim()
  return cleaned === "" ? "?" : cleaned.slice(0, 2).toUpperCase()
}

function OperatorHeader({
  session,
  identityPending,
  onSignOut,
}: {
  session?: OperatorSession
  identityPending: boolean
  onSignOut: () => void
}) {
  const roleLabel = session
    ? (ACTOR_TYPE_LABEL[session.actor_type] ?? session.actor_type)
    : null
  return (
    <header className="sticky top-0 z-40 flex h-14 items-center gap-3 border-b border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 md:px-8">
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
      </div>

      <div className="ml-auto flex items-center gap-3">
        {session ? (
          <div className="flex items-center gap-2.5">
            <span
              aria-hidden="true"
              className="grid size-7 place-items-center rounded-[var(--radius-pill)] border border-[var(--ops-border)] bg-[var(--ops-accent-soft)] text-[12px] font-semibold text-[var(--ops-accent)]"
            >
              {initialsFor(session.subject)}
            </span>
            <div className="hidden min-w-0 leading-tight sm:block">
              <span className="block max-w-[220px] truncate text-[14px] font-medium text-[var(--ops-text)]">
                {session.subject}
              </span>
              <span className="block text-[12px] text-[var(--ops-text-subtle)]">
                {roleLabel}
              </span>
            </div>
          </div>
        ) : identityPending ? (
          <Spinner aria-label="Loading operator identity" className="size-4" />
        ) : null}
        <ThemeControl />
        <Button variant="neutral" className="h-8 px-3 text-[14px]" onClick={onSignOut}>
          Sign out
        </Button>
      </div>
    </header>
  )
}

function OperatorNavigation() {
  const items = [
    { label: "Organizations", href: "/operator", active: true },
    { label: "Usage", href: "/operator/usage", active: false },
  ] as const
  return (
    <aside className="w-56 shrink-0 border-r border-[var(--ops-border)] bg-[var(--ops-surface)]">
      <nav aria-label="Operator navigation" className="flex flex-col gap-1 px-3 py-[22px]">
        {items.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            aria-current={item.active ? "page" : undefined}
            className={[
              "rounded-[4px] px-3 py-2 text-[15px] transition-colors",
              item.active
                ? "bg-[var(--ops-accent-soft)] font-medium text-[var(--ops-accent)]"
                : "text-[var(--ops-text-muted)] hover:bg-[var(--ops-surface-muted)] hover:text-[var(--ops-text)]",
            ].join(" ")}
          >
            {item.label}
          </Link>
        ))}
      </nav>
    </aside>
  )
}

export function OperatorDashboard({
  token,
  expiresAt,
  organizationId,
  onSignOut,
  onSessionExpired,
}: {
  token: string
  expiresAt: string
  organizationId: string
  onSignOut: () => void
  onSessionExpired: () => void
}) {
  useOperatorSessionExpiry(expiresAt, onSessionExpired)

  async function loadSession(signal?: AbortSignal) {
    try {
      return await fetchOperatorSession(token, signal)
    } catch (error) {
      if (isUnauthorized(error)) {
        onSessionExpired()
      }
      throw error
    }
  }

  const sessionQuery = useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, "session", expiresAt],
    queryFn: ({ signal }) => loadSession(signal),
    retry: false,
  })

  const session = sessionQuery.data

  if (sessionQuery.isError && !isUnauthorized(sessionQuery.error)) {
    return (
      <div className="min-h-screen bg-[var(--ops-page-bg)] text-[var(--ops-text)]">
        <OperatorHeader identityPending={false} onSignOut={onSignOut} />
        <main className="mx-auto max-w-[1320px] px-4 py-8 md:px-8">
          <div
            role="alert"
            className="flex flex-col gap-3 rounded-[12px] border border-[var(--ops-danger-border)] bg-[var(--ops-danger-soft)] px-4 py-6 text-[15px] text-[var(--ops-text)]"
          >
            <div className="flex flex-col gap-1">
              <p className="font-medium">Could not load operator identity.</p>
              <p className="text-[var(--ops-text-muted)]">{errorDetail(sessionQuery.error)}</p>
            </div>
            <div className="flex items-center gap-2">
              <Button
                variant="neutral"
                className="h-8 px-3 text-[14px]"
                onClick={() => sessionQuery.refetch()}
              >
                Retry
              </Button>
              <Button variant="neutral" className="h-8 px-3 text-[14px]" onClick={onSignOut}>
                Sign out
              </Button>
            </div>
          </div>
        </main>
      </div>
    )
  }

  return (
    <div className="min-h-screen bg-[var(--ops-page-bg)] text-[var(--ops-text)]">
      <OperatorHeader
        session={session}
        identityPending={sessionQuery.isPending}
        onSignOut={onSignOut}
      />

      <div className="mx-auto flex min-h-[calc(100vh-3.5rem)] max-w-[1544px]">
        <OperatorNavigation />
        <main className="min-w-0 flex-1 px-4 py-8 md:px-8">
          <div className="flex flex-col gap-4">
            {sessionQuery.isPending ? (
              <div
                role="status"
                className="flex items-center justify-center gap-2 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 py-12 text-[15px] text-[var(--ops-text-subtle)]"
              >
                <Spinner aria-hidden="true" className="size-4" />
                Loading identity…
              </div>
            ) : (
              <OperatorOrganizationDetail
                token={token}
                expiresAt={expiresAt}
                organizationId={organizationId}
                onSessionExpired={onSessionExpired}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  )
}
