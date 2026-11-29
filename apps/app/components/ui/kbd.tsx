import { cn } from "@/lib/utils"

function Kbd({ className, ...props }: React.ComponentProps<"kbd">) {
  return (
    <kbd
      data-slot="kbd"
      className={cn(
        // Reskinned per DESIGN.md: contract uses subtle surface + body text, mono numerals.
        "h-5 w-fit min-w-5 gap-1 rounded-[3px] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-1 font-mono text-[11px] font-medium text-[var(--color-body)] in-data-[slot=tooltip-content]:border-[var(--color-invert)]/30 in-data-[slot=tooltip-content]:bg-[var(--color-invert)]/10 in-data-[slot=tooltip-content]:text-[var(--color-invert)] [&_svg:not([class*='size-'])]:size-3 pointer-events-none inline-flex items-center justify-center select-none",
        className
      )}
      {...props}
    />
  )
}

function KbdGroup({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <kbd
      data-slot="kbd-group"
      className={cn("gap-1 inline-flex items-center", className)}
      {...props}
    />
  )
}

export { Kbd, KbdGroup }
