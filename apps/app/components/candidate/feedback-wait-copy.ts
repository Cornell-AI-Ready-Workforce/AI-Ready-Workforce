import type { ScoreWaitCopy } from "@/components/candidate/scoring-stepper"
import type { WaitPhase } from "@/components/candidate/wait-phase"

const SCORING_STEPPER_FOOTER = "Your report opens automatically. Do not refresh the page."

// L187: the wait card's headline (wording H-A) and the line under the stepper
// (wording W1) change at 90 s and 120 s of wall-clock wait.
const WAIT_HEADLINES: Record<WaitPhase, string> = {
  0: "Preparing your feedback",
  90: "Your reviewers are reading your session",
  120: "Still writing your feedback",
}
const WAIT_LINES: Record<WaitPhase, string | null> = {
  0: null,
  90: "Still working. Most reports take two to three minutes.",
  120: "Almost there. Your report opens on its own.",
}

// The score-pending wait card.
export const WAIT_COPY: ScoreWaitCopy = {
  headlines: WAIT_HEADLINES,
  waitLines: WAIT_LINES,
  footer: SCORING_STEPPER_FOOTER,
  timedOutLines: [
    "Your feedback is taking longer than expected to prepare.",
    "Please contact your facilitator if it doesn’t appear shortly.",
  ],
}
