"use client"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { endResultsTimings } from "@/lib/aiw/page-timings"
import { FEEDBACK_RETIRED_MESSAGE } from "@/lib/aiw/retired-score"

// The feedback page's unavailable state. Its commit ends the feedback and
// results timings as an error (lib/aiw/page-timings).
export function FeedbackUnavailable({ error, onRefresh }: { error: string | null; onRefresh: () => void }) {
  return (
    <main
      ref={(node) => {
        if (node) endResultsTimings("feedback", "error")
      }}
      className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <section className="mx-auto w-full max-w-2xl overflow-x-hidden px-4 py-12 sm:px-8">
        <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-8 shadow-[var(--shadow-ambient)]">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="ruby">Unavailable</Badge>
          </div>
          <h1 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
            Your feedback isn’t available yet
          </h1>
          <p className="max-w-prose break-words text-[16px] leading-[1.55] text-[var(--color-body)]">
            {error ?? "Your feedback isn’t ready for this session yet."}
          </p>
          <div>
            <Button type="button" variant="neutral" onClick={onRefresh}>
              Refresh
            </Button>
          </div>
        </div>
      </section>
    </main>
  )
}

// L541-2: the report or score of this session is retired (L539). The state is
// final: no Refresh and no polling. Its commit ends the timings as an error.
export function FeedbackRetired({ page }: { page: "feedback" | "results" }) {
  return (
    <main
      ref={(node) => {
        if (node) endResultsTimings(page, "error")
      }}
      className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <section className="mx-auto w-full max-w-2xl overflow-x-hidden px-4 py-12 sm:px-8">
        <div className="rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8">
          <h1 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
            {FEEDBACK_RETIRED_MESSAGE}
          </h1>
        </div>
      </section>
    </main>
  )
}
