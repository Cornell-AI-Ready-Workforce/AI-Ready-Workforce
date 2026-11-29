import type { SelfAssessmentReadResult } from "@/actions/assessment-runs"
import type { SelfReflectionStatus } from "@/lib/aiw/types"

// The score wait cards change their headline and the line under the stepper
// at 90 s and 120 s of wall-clock wait (feedback L187, reflection L213).
export type WaitPhase = 0 | 90 | 120

function waitPhaseAt(elapsedMs: number): WaitPhase {
  if (elapsedMs >= 120_000) return 120
  return elapsedMs >= 90_000 ? 90 : 0
}

// Nondecreasing: a backward clock adjustment must not restore an earlier phase.
export function nextWaitPhase(current: WaitPhase, elapsedMs: number): WaitPhase {
  return Math.max(current, waitPhaseAt(elapsedMs)) as WaitPhase
}

// The view and its page both use these: the view to show the wait card, the
// page to skip the hand-off's session read while the wait card shows.

// The reflection shows the wait card until the Task 1 overall score exists.
export function reflectionScorePending(status: SelfReflectionStatus): boolean {
  return status.score_state === "pending"
}

// Failed reads cannot establish whether the candidate already saved a rating.
// An undefined field retains the API's missing-field behavior.
export function selfAssessmentWait(selfAssessment: SelfAssessmentReadResult | null | undefined): "rate" | "saved" | "error" | null {
  if (selfAssessment === null || (selfAssessment && "state" in selfAssessment)) return "error"
  if (selfAssessment?.recorded) return "saved"
  return selfAssessment === undefined || selfAssessment.required ? "rate" : null
}
