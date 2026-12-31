"use client"

import { useId, useRef, useState } from "react"
import { flushSync } from "react-dom"
import { useRouter } from "next/navigation"
import { CheckIcon } from "lucide-react"

import { submitSelfAssessmentAction } from "@/actions/assessment-runs"
import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import { cn } from "@/lib/utils"

// The self-assessment both arms answer in the score wait card (owner mock-up
// 2026-10-16, layout A, wording W1). The report, or the control arm's score,
// opens only after it is saved.

export const SELF_ASSESSMENT_READY_HEADLINE = "Your feedback is ready"
export const SELF_ASSESSMENT_WAIT_FOOTER = "Your report opens after you rate your work. Do not refresh the page."
export const SELF_ASSESSMENT_READY_FOOTER = "Your report opens after you rate your work."

const QUESTION = "How well do you think you did on the task?"
const RATINGS = [1, 2, 3, 4, 5] as const
const LOW_END = "Not well"
const HIGH_END = "Very well"
const COMMENT_LABEL = "Comments (optional)"
const COMMENT_MAX_LENGTH = 2500
const SAVE_LABEL = "Save self-assessment"
const SEE_FEEDBACK_LABEL = "See my feedback"
const NO_RATING_ERROR = "Choose a rating."
// A rejected action has no error text of its own; this is the usefulness
// question's live retry line, so a failed save adds no new words.
const SAVE_FAILED_ERROR = "Your response couldn’t be saved. Try again."
const READ_FAILED_ERROR = "Your self-assessment couldn’t be loaded. Refresh and try again."

/**
 * The self-assessment part of a wait card: `rate` while grading runs, `ready`
 * once grading ended before the save, `saved` after the save, `error` after a
 * failed status read, null for none.
 */
export type SelfAssessmentWait = "rate" | "ready" | "saved" | "error" | null

export function SelfAssessmentSaved() {
  return (
    <p className="flex items-center gap-1.5 text-[14px] leading-[1.5] text-[var(--color-body)]">
      <CheckIcon aria-hidden="true" className="size-3.5 text-[var(--color-accent)]" strokeWidth={2.5} />
      Self-assessment saved
    </p>
  )
}

// The wait card's part under the status region: the form while it asks, or an
// error and Refresh after a failed status read, which cannot show whether the
// rating was saved. The Refresh stays mounted when the card times out.
export function SelfAssessmentPart({
  sessionId,
  selfAssessment,
  onRefresh,
}: {
  sessionId: string
  selfAssessment: SelfAssessmentWait
  onRefresh: () => void
}) {
  if (selfAssessment === "rate" || selfAssessment === "ready") {
    return <SelfAssessmentForm sessionId={sessionId} ready={selfAssessment === "ready"} />
  }
  if (selfAssessment !== "error") return null
  return (
    <div className="mt-2 flex flex-col gap-4 border-t border-[var(--color-border-default)] pt-6">
      <p role="alert" className="text-[14px] leading-[1.5] text-[var(--color-ruby)]">
        {READ_FAILED_ERROR}
      </p>
      <div>
        <Button type="button" variant="neutral" onClick={onRefresh}>
          Refresh
        </Button>
      </div>
    </div>
  )
}

// `ready` changes only the button text. The wait card keeps this form at one
// place in its tree, so a choice or comment survives the 3 s refresh polls and
// the move from grading to ready. `standalone` is the form as a page's only
// content: the question is the page heading, and no rule separates it from a
// status region above.
export function SelfAssessmentForm({
  sessionId,
  ready,
  standalone = false,
}: {
  sessionId: string
  ready: boolean
  standalone?: boolean
}) {
  const Question = standalone ? "h1" : "p"
  const router = useRouter()
  const id = useId()
  const [rating, setRating] = useState<number | null>(null)
  const [comment, setComment] = useState("")
  const [noRatingPressed, setNoRatingPressed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  // `saving` is a render behind a synchronous second click, so the re-entry
  // guard is a ref.
  const inFlightRef = useRef(false)
  const firstChoiceRef = useRef<HTMLElement>(null)
  const missing = noRatingPressed && rating === null
  const questionId = `${id}-question`
  const errorId = `${id}-error`
  const commentId = `${id}-comment`
  const endIds: Partial<Record<number, string>> = { 1: `${id}-low`, 5: `${id}-high` }

  async function save(): Promise<void> {
    if (inFlightRef.current) return
    if (rating === null) {
      // Commit the error before focus moves, so the focused choice already carries it.
      flushSync(() => setNoRatingPressed(true))
      firstChoiceRef.current?.focus()
      return
    }
    inFlightRef.current = true
    setSaving(true)
    setError(null)
    // No try/finally: the React Compiler cannot lower a finalizer clause.
    const result = await submitSelfAssessmentAction(sessionId, { rating, comment: comment.trim() || null }).catch(() => null)
    if (result?.ok) {
      // The refreshed server state replaces this form; the button stays disabled until then.
      router.refresh()
      return
    }
    inFlightRef.current = false
    setSaving(false)
    setError(result?.error ?? SAVE_FAILED_ERROR)
  }

  return (
    <div className={cn("flex flex-col gap-4", !standalone && "mt-2 border-t border-[var(--color-border-default)] pt-6")}>
      <div className="flex flex-col gap-2">
        <Question id={questionId} className="text-[17px] font-medium leading-[1.4] text-[var(--color-heading)]">
          {QUESTION}
        </Question>
        <RadioGroup
          value={rating}
          onValueChange={(value) => setRating(value as number)}
          aria-labelledby={questionId}
          aria-invalid={missing || undefined}
          aria-describedby={missing ? errorId : undefined}
          className="flex flex-wrap gap-2"
        >
          {RATINGS.map((value) => {
            // Also on each choice: a screen reader may skip the group's description when focus lands on a choice.
            const describedBy = [endIds[value], missing ? errorId : undefined].filter(Boolean).join(" ")
            return (
              // The label wraps its radio, so the control is associated, and its number names the radio.
              // react-doctor-disable-next-line react-doctor/label-has-associated-control
              <label key={value} className="relative inline-flex">
                {/* The radio covers the box and stays transparent; the box after it shows its state. */}
                <RadioGroupItem
                  ref={value === 1 ? firstChoiceRef : undefined}
                  value={value}
                  aria-describedby={describedBy || undefined}
                  className="absolute inset-0 size-full cursor-pointer rounded-[var(--radius-control)] border-0 opacity-0 after:hidden"
                />
                <span className="inline-flex h-9 w-11 items-center justify-center rounded-[var(--radius-control)] border border-[var(--color-border-default)] text-[15px] font-medium tabular-nums text-[var(--color-heading)] transition-colors duration-[120ms] peer-hover:bg-[var(--color-surface-subtle)] peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-[var(--color-accent)] peer-data-checked:border-[var(--color-accent)] peer-data-checked:bg-[var(--color-accent)] peer-data-checked:text-[var(--color-invert)] motion-reduce:transition-none">
                  {value}
                </span>
              </label>
            )
          })}
        </RadioGroup>
        <p className="flex w-[252px] max-w-full justify-between text-[13px] leading-[1.4] text-[var(--color-muted)]">
          <span id={endIds[1]}>{LOW_END}</span>
          <span id={endIds[5]}>{HIGH_END}</span>
        </p>
        {missing ? (
          <p id={errorId} className="text-[13px] leading-[1.5] text-[var(--color-ruby)]">
            {NO_RATING_ERROR}
          </p>
        ) : null}
      </div>
      <div className="flex flex-col gap-2">
        <Label
          htmlFor={commentId}
          className="text-[12px] font-semibold uppercase tracking-[0.08em] text-[var(--color-heading)]"
        >
          {COMMENT_LABEL}
        </Label>
        <Textarea
          id={commentId}
          value={comment}
          maxLength={COMMENT_MAX_LENGTH}
          onChange={(event) => setComment(event.target.value)}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          variant="primary"
          disabled={saving}
          aria-busy={saving || undefined}
          onClick={() => void save()}
        >
          {saving ? <Spinner aria-hidden="true" className="size-3.5" /> : null}
          {ready ? SEE_FEEDBACK_LABEL : SAVE_LABEL}
        </Button>
      </div>
      {error ? (
        <p role="alert" className="text-[14px] leading-[1.5] text-[var(--color-ruby)]">
          {error}
        </p>
      ) : null}
    </div>
  )
}
