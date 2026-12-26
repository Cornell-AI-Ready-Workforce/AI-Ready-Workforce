import type { ReactNode } from "react"

import { cn } from "@/lib/utils"

/** Section label - 14/600 sentence case, heading color. */
function Eyebrow({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <span
      className={cn(
        "text-[14px] font-semibold text-[var(--color-heading)]",
        className
      )}
    >
      {children}
    </span>
  )
}

export { Eyebrow }
