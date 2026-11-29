import { cva } from "class-variance-authority"

const toggleVariants = cva(
  "hover:text-foreground aria-pressed:bg-muted focus-visible:border-ring focus-visible:ring-ring/50 aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive gap-1 rounded-[var(--radius-control)] text-base font-medium transition-colors [&_svg:not([class*='size-'])]:size-4 group/toggle hover:bg-muted inline-flex items-center justify-center whitespace-nowrap outline-none focus-visible:ring-[3px] disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "bg-transparent",
        outline: "border-input hover:bg-muted border bg-transparent",
        // Portal segmented control (DESIGN.md portal register): the pressed
        // option takes the card fill and a 1.5 px inset ring in label colour.
        segmented:
          "rounded-none bg-transparent font-normal text-[var(--color-body)] tabular-nums hover:bg-transparent hover:text-[var(--color-heading)] not-first:border-l not-first:border-[var(--color-border-default)] aria-pressed:bg-[var(--color-surface-card)] aria-pressed:text-[var(--color-heading)] aria-pressed:shadow-[inset_0_0_0_1.5px_var(--color-label)]!",
      },
      size: {
        default: "h-8 min-w-8 px-2.5",
        sm: "h-8 min-w-8 px-3",
        lg: "h-10 min-w-10 px-2.5",
        portal: "h-9 px-3 text-portal-small",
        "portal-sm": "h-[30px] px-2.5! text-portal-micro uppercase tracking-[0.08em]",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

export { toggleVariants }
