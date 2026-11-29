"use client"

import * as React from "react"

import { cn } from "@/lib/utils"

function Label({ className, ...props }: React.ComponentProps<"label">) {
  return (
    // Generic shadcn primitive: htmlFor is supplied by call sites, so it cannot
    // name a control at the definition site. Validated false positive.
    // react-doctor-disable-next-line react-doctor/label-has-associated-control
    <label
      data-slot="label"
      className={cn(
        "gap-2 text-base leading-none font-medium group-data-[disabled=true]:opacity-50 peer-disabled:opacity-50 flex items-center select-none group-data-[disabled=true]:pointer-events-none peer-disabled:cursor-not-allowed",
        className
      )}
      {...props}
    />
  )
}

export { Label }
