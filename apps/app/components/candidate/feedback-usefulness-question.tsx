"use client"

import type { Ref } from "react"

import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group"
import type { FeedbackUsefulness } from "@/lib/aiw/types"

// ADR 0026 D103: the one required question both arms ask under the reflection.
// The answer is never scored — it lands only in the derived export.

export const FEEDBACK_USEFULNESS_QUESTION =
  "How useful was the feedback and reflection activity on this page?"
// The terminal report (Task 2, or a single sitting) has no reflection boxes.
export const TERMINAL_FEEDBACK_USEFULNESS_QUESTION = "How useful was the feedback on this page?"
// L282: the inline error, and the same item in the Begin Task 2 gap list.
export const FEEDBACK_USEFULNESS_UNANSWERED = "Answer the question about the feedback."
const UNANSWERED_ERROR_ID = "feedback-usefulness-error"

export const FEEDBACK_USEFULNESS_OPTIONS: readonly { value: FeedbackUsefulness; label: string }[] = [
  { value: "not_at_all", label: "Not at all" },
  { value: "slightly", label: "Slightly" },
  { value: "moderately", label: "Moderately" },
  { value: "very", label: "Very" },
  { value: "extremely", label: "Extremely" },
]

export function FeedbackUsefulnessQuestion({
  value,
  onValueChange,
  disabled = false,
  question = FEEDBACK_USEFULNESS_QUESTION,
  unanswered = false,
  firstOptionRef,
}: {
  value: FeedbackUsefulness | null
  onValueChange: (value: FeedbackUsefulness) => void
  disabled?: boolean
  question?: string
  /** Shows the unanswered error under the options. */
  unanswered?: boolean
  /** The first option, which a Begin Task 2 press focuses when this question is the first gap. */
  firstOptionRef?: Ref<HTMLButtonElement>
}) {
  return (
    <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-6 pt-5 pb-6">
      <p className="max-w-prose text-[17px] font-medium leading-[1.4] text-[var(--color-heading)]">
        {question}
      </p>
      <ToggleGroup
        spacing={2}
        value={value === null ? [] : [value]}
        // The answer is required, so an unpress (an empty selection) is ignored
        // rather than reported back as "no answer".
        onValueChange={(next) => {
          const chosen = next[0] as FeedbackUsefulness | undefined
          if (chosen !== undefined) onValueChange(chosen)
        }}
        disabled={disabled}
        aria-label={question}
        // aria-invalid is not supported on role="group", so only the description links the error.
        aria-describedby={unanswered ? UNANSWERED_ERROR_ID : undefined}
        className="grid w-full grid-cols-2 sm:grid-cols-5"
      >
        {FEEDBACK_USEFULNESS_OPTIONS.map((option, index) => (
          <ToggleGroupItem
            key={option.value}
            ref={index === 0 ? firstOptionRef : undefined}
            // Also on each option: a screen reader may skip the group's description when focus lands on an option.
            aria-describedby={unanswered ? UNANSWERED_ERROR_ID : undefined}
            type="button"
            variant="outline"
            value={option.value}
            // Base UI marks the chosen item with aria-pressed (no Radix data-state).
            className="h-10 w-full border-[var(--color-border-control)] bg-[var(--color-surface-card)] px-4 text-[15px] text-[var(--color-heading)] hover:bg-[var(--color-accent-tint)] aria-pressed:border-[var(--color-accent)] aria-pressed:bg-[var(--color-accent)] aria-pressed:text-[var(--color-invert)] aria-pressed:hover:bg-[var(--color-accent)] aria-pressed:hover:text-[var(--color-invert)]"
          >
            {option.label}
          </ToggleGroupItem>
        ))}
      </ToggleGroup>
      {unanswered ? (
        <p id={UNANSWERED_ERROR_ID} className="text-[13px] leading-[1.5] text-[var(--color-ruby)]">
          {FEEDBACK_USEFULNESS_UNANSWERED}
        </p>
      ) : null}
    </div>
  )
}
