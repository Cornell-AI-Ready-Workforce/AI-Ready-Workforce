"use client"

import { type ReactNode } from "react"

import {
  OperatorLoading,
  OperatorReadError,
  useOperatorQuery,
} from "@/components/operator/operator-query"
import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import { ORGANIZATIONS_HREF, SCENARIOS_HREF, USAGE_HREF } from "@/components/operator/ops-portal-links"
import { OpsShell, type OpsShellSection } from "@/components/operator/ops-shell"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { useOperatorSessionExpiry } from "@/hooks/use-operator-session-expiry"
import { fetchOperatorSession } from "@/lib/aiw/operator-client"

// Operations portal (WS23) on the platform host: the shell every operator
// screen shares. The organizations list and usage screens have their own
// modules, so those routes do not load the org detail and scenario screens.
// Operator JWTs live in sessionStorage, so every call runs client side
// through the operator BFF routes.

export function PageAlert({ children }: { children: ReactNode }) {
  return (
    <Alert className="max-w-xl">
      <AlertDescription>{children}</AlertDescription>
    </Alert>
  )
}

export function OpsPortalShell({
  session,
  section,
  children,
}: {
  session: ActiveOperatorSession
  section: OpsShellSection
  children: ReactNode
}) {
  useOperatorSessionExpiry(session.expiresAt, session.onSessionExpired)
  const identity = useOperatorQuery(session, ["session"], (signal) => fetchOperatorSession(session.token, signal))
  return (
    <OpsShell
      section={section}
      organizationsHref={ORGANIZATIONS_HREF}
      scenariosHref={SCENARIOS_HREF}
      usageHref={USAGE_HREF}
      operatorEmail={identity.data?.subject ?? ""}
      onSignOut={session.onSignOut}
    >
      {identity.isPending ? (
        <OperatorLoading label="Loading operator identity" />
      ) : identity.isError ? (
        <OperatorReadError title="Couldn't load operator identity" error={identity.error} onRetry={() => void identity.refetch()} />
      ) : (
        children
      )}
    </OpsShell>
  )
}
