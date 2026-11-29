import { cva } from "class-variance-authority"

// Badge tones: see apps/app/design/primitives.tsx and DESIGN.md section 4.
const badgeVariants = cva(
  "rounded-[var(--radius-control)] border px-2 transition-all has-data-[icon=inline-end]:pr-1.5 has-data-[icon=inline-start]:pl-1.5 [&>svg]:size-3! inline-flex items-center justify-center w-fit whitespace-nowrap shrink-0 [&>svg]:pointer-events-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive overflow-hidden group/badge",
  {
    variants: {
      variant: {
        neutral: "bg-[var(--color-surface-card)] text-[var(--color-heading)] border-[var(--color-surface-subtle)]",
        success: "bg-[var(--color-success-bg)] text-[var(--color-success-fg)] border-[var(--color-success-bd)]",
        accent: "bg-[var(--color-accent-tint)] text-[var(--color-accent)] border-[var(--color-accent-soft)]",
        ruby: "bg-[var(--color-ruby-bg)] text-[var(--color-ruby)] border-[var(--color-ruby-bd)]",
        warn: "bg-[var(--color-warn-bg)] text-[var(--color-warn-fg)] border-[var(--color-warn-bd)]",
        navy: "bg-[var(--color-surface-sunken)] text-[var(--color-heading)] border-[var(--color-border-default)]",
        magenta: "bg-[var(--color-magenta-tint)] text-[var(--color-magenta-fg)] border-[var(--color-magenta-bd)]",
        info: "bg-transparent text-[var(--color-info)] border-[var(--color-info-bd)]",
        default: "bg-primary text-primary-foreground border-transparent [a]:hover:bg-primary/80",
        secondary: "bg-secondary text-secondary-foreground border-transparent [a]:hover:bg-secondary/80",
        destructive: "bg-destructive/10 border-transparent [a]:hover:bg-destructive/20 focus-visible:ring-destructive/20 dark:focus-visible:ring-destructive/40 text-destructive dark:bg-destructive/20",
        outline: "border-border text-foreground [a]:hover:bg-muted [a]:hover:text-muted-foreground bg-input/30",
        ghost: "border-transparent hover:bg-muted hover:text-muted-foreground dark:hover:bg-muted/50",
        link: "border-transparent text-primary underline-offset-4 hover:underline",
      },
      size: {
        default: "h-5 gap-1 py-0.5 text-[12px] font-normal",
        // Portal register (WS23 mock): 24 px, 13 px / 500, 6 px radius.
        portal: "h-6 gap-[5px] rounded-[6px] text-portal-micro font-medium",
      },
    },
    defaultVariants: {
      variant: "neutral",
      size: "default",
    },
  }
)

export { badgeVariants }
