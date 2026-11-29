"use client"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

/** `?` marker for an open product decision; the tip names the shown default. */
export function DecisionMarker({ tip }: { tip: string }) {
  return (
    <Tooltip>
      <TooltipTrigger
        aria-label={`Open decision: ${tip}`}
        className="ml-1.5 inline-grid size-[18px] shrink-0 cursor-help place-items-center rounded-full border border-[var(--color-warn-bd)] bg-[var(--color-warn-bg)] align-middle text-[12px] leading-none font-semibold tracking-normal text-[var(--color-warn-fg)] normal-case focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
      >
        ?
      </TooltipTrigger>
      <TooltipContent className="max-w-sm px-3 py-2.5 text-[14px] font-normal tracking-normal normal-case">
        {tip}
      </TooltipContent>
    </Tooltip>
  )
}
