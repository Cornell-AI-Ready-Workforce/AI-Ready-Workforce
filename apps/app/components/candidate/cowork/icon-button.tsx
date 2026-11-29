import type { ComponentProps, ReactNode } from "react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

const ICON_BUTTON_SIZE: Record<26 | 30, string> = {
  26: "size-[26px]",
  30: "size-[30px]",
}

/** Quiet icon affordance for copy, close, dismiss, and panel toggle actions. */
function IconButton({
  icon,
  label,
  size = 26,
  className,
  ...rest
}: {
  icon: ReactNode
  label: string
  size?: 26 | 30
} & Omit<ComponentProps<typeof Button>, "children" | "size" | "variant" | "aria-label">) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-label={label}
      title={label}
      className={cn(
        "shrink-0 border-transparent bg-transparent p-0 text-[var(--color-muted)]",
        "hover:bg-[var(--color-accent-tint)] hover:text-[var(--color-accent)]",
        ICON_BUTTON_SIZE[size],
        className
      )}
      {...rest}
    >
      {icon}
    </Button>
  )
}

export { IconButton }
