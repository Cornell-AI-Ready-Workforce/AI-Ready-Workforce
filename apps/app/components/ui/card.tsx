import * as React from "react"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

// The small size keeps its data-attribute rules in the base string: they
// outrank a caller's plain padding or gap class (for example `py-0` on an
// operator card), and moving them into the variant would change that output.
const cardVariants = cva(
  "ring-[var(--color-border-default)] bg-card text-card-foreground gap-6 overflow-hidden rounded-[6px] py-6 text-base ring-1 shadow-[var(--shadow-soft)] has-[>img:first-child]:pt-0 data-[size=sm]:gap-4 data-[size=sm]:py-4 *:[img:first-child]:rounded-t-[6px] *:[img:last-child]:rounded-b-[6px] group/card flex flex-col",
  {
    variants: {
      size: {
        default: "",
        sm: "",
        // Candidate report cards (WS22 mock): the register's card radius, no
        // built-in padding, gap, or shadow; the content sets its own padding.
        // `shadow-none` wins over the base shadow by CSS order, as in the
        // existing `className="… shadow-none"` overrides.
        report: "gap-0 rounded-[var(--radius-card)] py-0 shadow-none",
        // Portal auth cards (WS23 mock): 1 px border, the register's card
        // radius, 24 px padding and 18 px gap. A real border, not the base
        // ring: the portal register's `--shadow-soft: none` voids the
        // composed box-shadow, which removes the ring too.
        portal: "gap-[18px] rounded-[var(--radius-card)] border border-[var(--color-border-default)] p-6 text-portal-body shadow-none ring-0",
      },
    },
    defaultVariants: {
      size: "default",
    },
  }
)

function Card({
  className,
  size = "default",
  ...props
}: React.ComponentProps<"div"> & { size?: NonNullable<VariantProps<typeof cardVariants>["size"]> }) {
  return (
    <div
      data-slot="card"
      data-size={size}
      className={cn(cardVariants({ size }), className)}
      {...props}
    />
  )
}

function CardHeader({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-header"
      className={cn(
        "gap-2 rounded-t-[6px] px-6 group-data-[size=sm]/card:px-4 [.border-b]:pb-6 group-data-[size=sm]/card:[.border-b]:pb-4 group/card-header @container/card-header grid auto-rows-min items-start has-data-[slot=card-action]:grid-cols-[1fr_auto] has-data-[slot=card-description]:grid-rows-[auto_auto]",
        className
      )}
      {...props}
    />
  )
}

function CardTitle({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-title"
      className={cn("text-lg font-medium", className)}
      {...props}
    />
  )
}

function CardDescription({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-description"
      className={cn("text-muted-foreground text-base", className)}
      {...props}
    />
  )
}

function CardAction({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-action"
      className={cn(
        "col-start-2 row-span-2 row-start-1 self-start justify-self-end",
        className
      )}
      {...props}
    />
  )
}

function CardContent({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-content"
      className={cn("px-6 group-data-[size=sm]/card:px-4", className)}
      {...props}
    />
  )
}

function CardFooter({ className, ...props }: React.ComponentProps<"div">) {
  return (
    <div
      data-slot="card-footer"
      className={cn("rounded-b-[6px] px-6 group-data-[size=sm]/card:px-4 [.border-t]:pt-6 group-data-[size=sm]/card:[.border-t]:pt-4 flex items-center", className)}
      {...props}
    />
  )
}

export {
  Card,
  CardHeader,
  CardFooter,
  CardTitle,
  CardAction,
  CardDescription,
  CardContent,
}
