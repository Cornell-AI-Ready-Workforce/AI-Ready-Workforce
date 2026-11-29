import { CircleAlertIcon } from "lucide-react"

import { FEEDBACK_USEFULNESS_UNANSWERED } from "@/components/candidate/feedback-usefulness-question"
import type { ReflectionFormState } from "@/components/candidate/self-reflection-form"

// L282: Begin Task 2 stays clickable on both between-task pages. A press checks
// every gap before it records anything. With a gap, it records nothing, shows
// each gap's inline error, lists the gaps under the button, and focuses the
// first gap. After that first press, the list follows the page as gaps close.

const SCORE_GAP = "Contact support about your Task 1 score."

export interface Task2Gap {
  /** The control a press focuses when this gap is first. */
  kind: "score" | "box" | "question"
  text: string
}

// Page order: the score box, the two boxes, then the question.
export function task2Gaps({
  scoreGate = false,
  shortFields,
  questionUnanswered,
}: {
  scoreGate?: boolean
  shortFields: ReflectionFormState["shortFields"]
  questionUnanswered: boolean
}): Task2Gap[] {
  const gaps: Task2Gap[] = []
  if (scoreGate) gaps.push({ kind: "score", text: SCORE_GAP })
  for (const field of shortFields) {
    gaps.push({ kind: "box", text: `Write at least 100 characters in “${field.label}”.` })
  }
  if (questionUnanswered) gaps.push({ kind: "question", text: FEEDBACK_USEFULNESS_UNANSWERED })
  return gaps
}

export function BeginTask2Gaps({ gaps }: { gaps: readonly Task2Gap[] }) {
  if (gaps.length === 0) return null
  return (
    <div
      role="alert"
      className="flex flex-col gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-4 py-3 text-[14px] leading-[1.5] text-[var(--color-heading)]"
    >
      <p className="flex items-start gap-2 font-medium">
        <CircleAlertIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-[var(--color-ruby)]" />
        <span>To begin Task 2:</span>
      </p>
      <ul className="flex list-disc flex-col gap-0.5 pl-5 marker:text-[var(--color-ruby)]">
        {gaps.map((gap) => (
          <li key={gap.text}>{gap.text}</li>
        ))}
      </ul>
    </div>
  )
}
