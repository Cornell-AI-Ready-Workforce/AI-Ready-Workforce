import * as React from "react"

import { cn } from "@/lib/utils"

function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        "flex min-h-24 w-full field-sizing-content resize-none rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-3 text-base text-[var(--color-heading)] transition-colors placeholder:text-[var(--color-muted)] outline-none focus-visible:border-[var(--color-accent)] focus-visible:ring-[3px] focus-visible:ring-[var(--color-accent)]/30 aria-invalid:border-[var(--color-ruby)] aria-invalid:ring-[3px] aria-invalid:ring-[var(--color-ruby)]/20 disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
}

export { Textarea }
