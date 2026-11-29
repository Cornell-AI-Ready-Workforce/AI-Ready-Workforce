import * as React from "react"
import { Input as InputPrimitive } from "@base-ui/react/input"

import { cn } from "@/lib/utils"

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <InputPrimitive
      type={type}
      data-slot="input"
      className={cn(
        "bg-[var(--color-surface-card)] border-[var(--color-border-control)] focus-visible:border-[var(--color-border-control)] focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] aria-invalid:ring-[var(--color-ruby)]/20 aria-invalid:border-[var(--color-ruby)] h-8 rounded-[var(--radius-control)] border px-3 py-1 text-base leading-5 transition-colors file:h-6 file:text-sm file:font-medium aria-invalid:ring-2 file:text-foreground placeholder:text-muted-foreground w-full min-w-0 outline-none file:inline-flex file:border-0 file:bg-transparent disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
}

export { Input }
