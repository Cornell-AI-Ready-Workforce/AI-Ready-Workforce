"use client"

import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import { OpsPortalShell } from "@/components/operator/ops-portal-shell"
import { OpsUsage } from "@/components/operator/ops-usage"

// The operator usage screen, which ops-portal.tsx loads once the operator is
// signed in.

export function UsageContent({ session }: { session: ActiveOperatorSession }) {
  return (
    <OpsPortalShell session={session} section="usage">
      <OpsUsage session={session} />
    </OpsPortalShell>
  )
}
