"use client"

import type { KeyboardEvent, ReactNode, Ref } from "react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

// The filmstrip under a deck's canvas: one thumbnail per slide. Shared by the
// deck_html_v1 deck and the output_html_v1 deck profile; each draws its own
// thumbnails.
export function SlideFilmstrip({
  ref,
  slides,
  slide,
  onSelect,
  onKeyDown,
  thumbnail,
}: {
  ref: Ref<HTMLDivElement>
  slides: number[]
  slide: number
  onSelect: (slide: number) => void
  onKeyDown: (event: KeyboardEvent<HTMLDivElement>) => void
  thumbnail: (slide: number) => ReactNode
}) {
  return (
      <div className="flex items-center gap-3">
        <div
          ref={ref}
          role="group"
          aria-label="Slides"
          onKeyDown={onKeyDown}
          className="flex min-w-0 flex-1 gap-1.5 overflow-x-auto p-[3px] ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent"
        >
          {slides.map((number) => {
            const current = number === slide
            return (
              <Button
                key={number}
                type="button"
                variant="quiet"
                data-slide-thumb={number}
                aria-label={`Slide ${number}`}
                aria-current={current ? "true" : undefined}
                onClick={() => onSelect(number)}
                className="h-auto shrink-0 flex-col items-stretch gap-1 p-1"
              >
                <span
                  data-testid="deck-thumbnail-frame"
                  className={cn(
                    // Strict containment: the fixed box clips and contains anything the slide paints.
                    "relative block h-14 w-[98px] overflow-hidden rounded-[var(--radius-control)] border bg-white [contain:strict]",
                    current
                      ? "border-transparent outline-2 outline-offset-1 outline-[var(--color-accent)]"
                      : "border-[var(--color-border-default)]",
                  )}
                >
                  {thumbnail(number)}
                </span>
                <span
                  className={cn(
                    "px-0.5 text-left text-[12px] tabular-nums",
                    current ? "font-medium text-[var(--color-accent)]" : "font-normal text-[var(--color-muted)]",
                  )}
                >
                  {number}
                </span>
              </Button>
            )
          })}
        </div>
        <span className="shrink-0 text-[14px] tabular-nums text-[var(--color-body)]">{`${slide} / ${slides.length}`}</span>
      </div>
  )
}
