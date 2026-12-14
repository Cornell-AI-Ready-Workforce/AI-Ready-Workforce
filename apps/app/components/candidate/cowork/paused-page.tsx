"use client"

import { PauseIcon, PlayIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import { Button } from "@/components/ui/button"

// L743: while the timer is paused, a page of its own covers the whole
// workspace: the brand at the top left, the pause mark, "Paused", the time
// left and Resume. The workspace stays mounted under it and inert, so nothing
// the candidate typed is lost. The seconds come from the server and do not
// count down here; sizes follow the picked mock-up ("Full page").
export function PausedPage({
  remainingSeconds,
  resuming,
  error,
  onResume,
}: {
  remainingSeconds: number | null
  resuming: boolean
  error: string | null
  onResume: () => void
}) {
  const minutes = remainingSeconds === null ? null : Math.floor(remainingSeconds / 60)
  const seconds = remainingSeconds === null ? null : remainingSeconds % 60
  return (
    <section
      role="dialog"
      aria-modal="true"
      aria-labelledby="cowork-paused-title"
      className="fixed inset-0 z-50 flex flex-col bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <header className="flex h-12 shrink-0 items-center px-4">
        <div className="flex items-center gap-2">
          <BrandMark bare className="size-6" />
          <span className="text-[14px] font-medium text-[var(--color-heading)]">AI-Ready Workforce</span>
        </div>
      </header>
      <div className="grid flex-1 place-items-center p-6">
        <div className="flex w-[520px] max-w-full flex-col items-center gap-8 pt-2 text-center">
          <div className="flex flex-col items-center gap-5">
            <span
              aria-hidden="true"
              className="grid size-12 place-items-center rounded-full bg-[var(--color-accent-tint)] text-[var(--color-accent)]"
            >
              <PauseIcon className="size-5" />
            </span>
            <h1
              id="cowork-paused-title"
              className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[var(--color-heading)]"
            >
              Paused
            </h1>
          </div>
          <div className="flex flex-col items-center gap-3">
            {minutes !== null && seconds !== null ? (
              <span className="font-mono text-[112px] leading-none font-medium tracking-[-0.03em] text-[var(--color-heading)] tabular-nums">
                {String(minutes).padStart(2, "0")}:{String(seconds).padStart(2, "0")}
              </span>
            ) : null}
            <span className="text-[13px] leading-[1.2] font-medium tracking-[0.04em] text-[var(--color-muted)]">
              Time left
            </span>
          </div>
          <p className="text-[16px] leading-[1.45] text-[var(--color-body)]">
            The timer is stopped. Your work is saved.
          </p>
          <div className="flex flex-col items-center gap-4">
            {/* The mock-up's 48 px height; the shared primary variant gives the
                radius, colours, hover and focus ring. */}
            <Button
              type="button"
              variant="primary"
              autoFocus
              disabled={resuming}
              onClick={onResume}
              className="h-12 min-w-[240px] gap-2 px-6 text-[16px] leading-none"
            >
              <PlayIcon aria-hidden="true" className="size-4" />
              {resuming ? "Resuming…" : "Resume"}
            </Button>
            {error ? (
              <p role="alert" className="text-[14px] text-[var(--color-ruby)]">
                {error}
              </p>
            ) : null}
          </div>
        </div>
      </div>
    </section>
  )
}
