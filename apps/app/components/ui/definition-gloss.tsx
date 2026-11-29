"use client"

import { useRef, useState } from "react"
import { InfoIcon } from "lucide-react"

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"

export function DefinitionGloss({ label, definition }: { label: string; definition: string }) {
  const [open, setOpen] = useState(false)
  const pendingPointerModality = useRef<string | null>(null)

  return (
    <Tooltip open={open} onOpenChange={setOpen}>
      <TooltipTrigger
        closeOnClick={false}
        render={
          <button
            type="button"
            aria-label={`What ${label} measures`}
            onPointerDown={(event) => {
              pendingPointerModality.current = event.pointerType
            }}
            onPointerCancel={() => {
              pendingPointerModality.current = null
            }}
            onClick={() => {
              const modality = pendingPointerModality.current
              pendingPointerModality.current = null
              if (modality === null || modality === "mouse") return
              setOpen((previous) => !previous)
            }}
            className="inline-flex size-6 shrink-0 cursor-help items-center justify-center rounded-[var(--radius-control)] text-[var(--color-muted)] transition-colors hover:text-[var(--color-heading)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
          >
            <InfoIcon aria-hidden="true" className="size-3.5" />
          </button>
        }
      />
      <TooltipContent>{definition}</TooltipContent>
    </Tooltip>
  )
}
