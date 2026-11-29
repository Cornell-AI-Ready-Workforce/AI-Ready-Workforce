"use client"

import { OperatorDashboard } from "@/components/operator/operator-dashboard"
import { OperatorSessionGate } from "@/components/operator/operator-session-gate"

/** Legacy operator console: an organization's research page. */
export function OperatorConsole({ organizationId }: { organizationId: string }) {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OperatorDashboard
          key={session.expiresAt}
          token={session.token}
          expiresAt={session.expiresAt}
          organizationId={organizationId}
          onSessionExpired={session.onSessionExpired}
          onSignOut={session.onSignOut}
        />
      )}
    </OperatorSessionGate>
  )
}
