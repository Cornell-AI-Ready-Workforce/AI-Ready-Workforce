"use client"

import { OperatorSessionGate } from "@/components/operator/operator-session-gate"
import { OpsPortalShell } from "@/components/operator/ops-portal-shell"
import { OpsUsage } from "@/components/operator/ops-usage"

// The operator usage screen.

export function OpsUsageScreen() {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="usage">
          <OpsUsage session={session} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}
