import type { ReactNode } from "react"

import { requireNonProductionDevSurface } from "@/app/dev/production-guard"

/**
 * NODE_ENV guard for /dev/preview/*. These routes are developer harnesses, not
 * product routes, so they MUST 404 in production builds.
 */
export default function DevPreviewLayout({ children }: { children: ReactNode }) {
  requireNonProductionDevSurface()
  return <>{children}</>
}
