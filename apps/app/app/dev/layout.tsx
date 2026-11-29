import type { ReactNode } from "react"

import { requireNonProductionDevSurface } from "@/app/dev/production-guard"

export default function DevLayout({ children }: { children: ReactNode }) {
  requireNonProductionDevSurface()
  return <>{children}</>
}
