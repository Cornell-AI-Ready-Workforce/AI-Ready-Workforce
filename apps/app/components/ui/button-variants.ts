import { cva } from "class-variance-authority"

// Button variants: see apps/app/design/primitives.tsx and DESIGN.md section 4.
// Contract variants: primary | ghost | quiet | neutral | dark | info | warning.
const buttonVariants = cva(
  "focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive dark:aria-invalid:border-destructive/50 rounded-[var(--radius-control)] border border-transparent bg-clip-padding text-base font-medium aria-invalid:ring-[3px] [&_svg:not([class*='size-'])]:size-4 inline-flex items-center justify-center whitespace-nowrap transition-colors duration-[120ms] ease-[cubic-bezier(0.4,0,0.2,1)] disabled:pointer-events-none disabled:opacity-50 aria-disabled:pointer-events-none aria-disabled:opacity-50 [&_svg]:pointer-events-none shrink-0 [&_svg]:shrink-0 outline-none group/button select-none",
  {
    variants: {
      variant: {
        primary:
          "bg-[var(--color-accent)] text-[var(--color-invert)] border-transparent hover:bg-[var(--color-accent-hover)] active:bg-[var(--color-accent-deep)]",
        ghost:
          "bg-transparent text-[var(--color-accent)] border border-[var(--color-border-control)] hover:bg-[var(--color-accent-tint)] active:bg-[var(--color-accent-tint-hi)]",
        quiet:
          "bg-transparent text-[var(--color-body)] border-transparent hover:bg-[var(--color-accent-tint)] hover:text-[var(--color-heading)] active:bg-[var(--color-accent-tint-hi)]",
        neutral:
          "bg-[var(--color-surface-card)] text-[var(--color-heading)] border border-[var(--color-border-control)] hover:bg-[var(--color-surface-subtle)]",
        dark:
          "bg-[var(--color-heading)] text-[var(--color-invert)] border-transparent hover:opacity-90",
        info:
          "bg-transparent text-[var(--color-info)] border border-[var(--color-info-bd)] hover:bg-[var(--color-info)]/5",
        warning:
          "bg-[var(--ops-warning)] text-[var(--color-invert)] border-transparent hover:opacity-90 active:opacity-80",
        // Portal operator-view banner (inverted heading/canvas strip).
        banner:
          "bg-transparent text-current border-current hover:bg-[var(--color-canvas)]/10",
      },
      size: {
        sm: "h-[26px] gap-1 px-3 text-sm has-data-[icon=inline-end]:pr-2 has-data-[icon=inline-start]:pl-2 [&_svg:not([class*='size-'])]:size-3",
        md: "h-8 gap-1.5 px-4 has-data-[icon=inline-end]:pr-3 has-data-[icon=inline-start]:pl-3",
        lg: "h-10 gap-1.5 px-4 has-data-[icon=inline-end]:pr-3 has-data-[icon=inline-start]:pl-3",
        default: "h-9 gap-1.5 px-3 has-data-[icon=inline-end]:pr-2.5 has-data-[icon=inline-start]:pl-2.5",
        xs: "h-6 gap-1 px-2.5 text-sm has-data-[icon=inline-end]:pr-2 has-data-[icon=inline-start]:pl-2 [&_svg:not([class*='size-'])]:size-3",
        icon: "size-9",
        "icon-xs": "size-6 [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-8",
        "icon-lg": "size-10",
        // Portal register (WS23 mock): 38 / 32 / 46 px, 16 / 15 px type.
        portal: "h-[38px] gap-1.5 px-3.5 text-portal-body",
        "portal-sm": "h-8 gap-1.5 px-[11px] text-portal-small",
        "portal-lg": "h-[46px] gap-1.5 px-5 text-portal-body",
      },
    },
    defaultVariants: {
      variant: "neutral",
      size: "md",
    },
  }
)

export { buttonVariants }
