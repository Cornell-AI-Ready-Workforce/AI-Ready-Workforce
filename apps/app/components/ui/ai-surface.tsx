"use client"

import * as React from "react"
import { SparklesIcon } from "lucide-react"

import { cn } from "@/lib/utils"

/**
 * AISurface — wrapper for AI-generated content.
 *
 * Contract (DESIGN.md §8 + design/primitives.tsx):
 *   - Inputs (`basis`) shown when supplied — no black-box outputs
 *   - Sparkle icon is the lucide Sparkles glyph at 12px in --color-accent — no emoji
 *   - Background is --color-accent-tint so AI text is visually distinct
 *   - `actions` slot enforces the accept/reject pattern
 */
export interface AISurfaceProps extends React.HTMLAttributes<HTMLDivElement> {
  basis?: React.ReactNode
  actions?: React.ReactNode
  label?: React.ReactNode
}

export function AISurface({
  basis,
  actions,
  label = "Suggestion",
  className,
  children,
  ...rest
}: AISurfaceProps) {
  return (
    <div
      data-slot="ai-surface"
      className={cn(
        "flex flex-col gap-2 rounded-[var(--radius-card)] border border-[var(--color-accent-soft)] bg-[var(--color-accent-tint)] p-4",
        className,
      )}
      {...rest}
    >
      <div className="flex flex-col gap-0.5">
        <div className="flex items-center gap-2 text-[14px] whitespace-nowrap text-[var(--color-accent)]">
          <SparklesIcon aria-hidden="true" className="size-3 shrink-0" />
          <span className="font-medium">{label}</span>
        </div>
        {basis ? (
          <div className="pl-5 text-[12px] leading-[1.4] text-[var(--color-body)]">
            {basis}
          </div>
        ) : null}
      </div>
      <div className="text-[16px] leading-[1.45] text-[var(--color-heading)]">
        {children}
      </div>
      {actions ? <div className="mt-1 flex gap-1.5">{actions}</div> : null}
    </div>
  )
}
