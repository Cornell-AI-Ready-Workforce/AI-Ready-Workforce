import { cva } from "class-variance-authority"

const tabsListVariants = cva(
  "rounded-[var(--radius-control)] p-[3px] group-data-horizontal/tabs:h-8 group-data-vertical/tabs:rounded-[var(--radius-card)] data-[variant=line]:rounded-none group/tabs-list text-muted-foreground inline-flex w-fit items-center justify-center group-data-vertical/tabs:h-fit group-data-vertical/tabs:flex-col",
  {
    variants: {
      variant: {
        default: "bg-muted",
        line: "gap-1 bg-transparent",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

export { tabsListVariants }
