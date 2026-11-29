"use client"

import { useRef, useState } from "react"

import { submitFeedbackReactionAction } from "@/actions/assessment-runs"
import { FeedbackUsefulnessQuestion, TERMINAL_FEEDBACK_USEFULNESS_QUESTION } from "@/components/candidate/feedback-usefulness-question"
import { Button } from "@/components/ui/button"
import type { FeedbackUsefulness } from "@/lib/aiw/types"

export const REACTION_FAILED_ERROR = "Your response couldn’t be saved. Try again."

// The terminal sitting (Task 2, or a single-attempt sitting) has no Begin Task 2
// press to fold the answer into, so it keeps its own Submit for the same
// usefulness question. It GATES completion — the backend withholds the
// completion code until the reaction is recorded — so on success (including the
// already-recorded 409 the action folds into ok) it reports upward via
// `onRecorded` and the parent re-reads the debrief.
export function TerminalReactionStep({
  sessionId,
  onRecorded,
}: {
  sessionId: string
  onRecorded: () => void
}) {
  const [usefulness, setUsefulness] = useState<FeedbackUsefulness | null>(null)
  const [status, setStatus] = useState<"idle" | "submitting" | "error">("idle")
  const [error, setError] = useState<string | null>(null)
  const inFlightRef = useRef(false)

  async function submit(): Promise<void> {
    if (!usefulness || inFlightRef.current) return
    inFlightRef.current = true
    setStatus("submitting")
    setError(null)
    try {
      const result = await submitFeedbackReactionAction(sessionId, usefulness)
      if (result.ok) {
        onRecorded()
        return
      }
      setStatus("error")
      inFlightRef.current = false
      setError(result.error ?? REACTION_FAILED_ERROR)
    } catch {
      // A rejected action promise (transport failure) is not a typed {ok:false};
      // surface it as a retryable error instead of leaving the button on "Submitting".
      setStatus("error")
      inFlightRef.current = false
      setError(REACTION_FAILED_ERROR)
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <FeedbackUsefulnessQuestion
        value={usefulness}
        onValueChange={setUsefulness}
        disabled={status === "submitting"}
        question={TERMINAL_FEEDBACK_USEFULNESS_QUESTION}
      />
      <div>
        <Button
          type="button"
          variant="primary"
          disabled={!usefulness || status === "submitting"}
          onClick={() => void submit()}
        >
          {status === "submitting" ? "Submitting" : "Submit"}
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
