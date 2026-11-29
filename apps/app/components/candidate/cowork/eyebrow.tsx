import type { ReactNode } from "react"

import { cn } from "@/lib/utils"

/** Section label - 13/600 sentence case, body color (L609). */
function Eyebrow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "text-[13px] font-semibold text-[var(--color-body)]",
        className
      )}
    >
      {children}
    </span>
  )
}

export { Eyebrow }
