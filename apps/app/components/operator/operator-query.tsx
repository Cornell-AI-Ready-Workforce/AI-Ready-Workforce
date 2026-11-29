"use client"

import { keepPreviousData, useQuery } from "@tanstack/react-query"

import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import { PortalPage } from "@/components/portal/portal-page"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { OperatorApiError, operatorErrorMessage, OPERATOR_QUERY_KEY } from "@/lib/aiw/operator-client"

// Shared by the WS23 operator screens: portal-view reads and the ops
// organizations and detail pages.

export function OperatorLoading({ label }: { label: string }) {
  return (
    <div role="status" className="flex min-h-[40vh] items-center justify-center">
      <Spinner aria-label={label} className="size-5" />
    </div>
  )
}

export function OperatorReadError({
  title,
  error,
  message = operatorErrorMessage(error),
  onRetry,
}: {
  title: string
  error: unknown
  /** Copy for a coded failure; defaults to the BFF detail. */
  message?: string
  onRetry: () => void
}) {
  return (
    <PortalPage>
      <Alert className="max-w-xl">
        <AlertTitle>{title}</AlertTitle>
        <AlertDescription className="flex flex-col items-start gap-3">
          {message}
          <Button variant="neutral" size="portal-sm" onClick={onRetry}>
            Try again
          </Button>
        </AlertDescription>
      </Alert>
    </PortalPage>
  )
}

/**
 * A 401 from any operator read ends the session. `keepPrevious` shows the last result while a new key loads (paging).
 * `enabled: false` defers the read, e.g. until a dialog opens.
 */
export function useOperatorQuery<T>(
  session: ActiveOperatorSession,
  key: unknown[],
  load: (signal: AbortSignal) => Promise<T>,
  { keepPrevious = false, enabled = true }: { keepPrevious?: boolean; enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, ...key, session.expiresAt],
    queryFn: async ({ signal }) => {
      try {
        return await load(signal)
      } catch (error) {
        if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
        throw error
      }
    },
    retry: false,
    enabled,
    placeholderData: keepPrevious ? keepPreviousData : undefined,
  })
}
