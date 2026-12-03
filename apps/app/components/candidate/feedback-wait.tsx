"use client"

import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"
import { WAIT_COPY } from "@/components/candidate/feedback-wait-copy"
import { ScoreWaitCard } from "@/components/candidate/scoring-stepper"
import type { ScoreWait } from "@/components/candidate/use-score-wait"
import { selfAssessmentWait } from "@/components/candidate/wait-phase"

// The /feedback wait card, split from session-feedback-view.tsx (file-size
// baseline). `self_assessment`: grading ended before the self-assessment was
// saved. The same card keeps a choice in progress; nothing polls until the save.
export function FeedbackWait({
  snapshot,
  sessionId,
  wait,
}: {
  snapshot: AssessmentDebriefSnapshot
  sessionId: string
  wait: ScoreWait<AssessmentDebriefSnapshot>
}) {
  const ready = snapshot.state === "self_assessment"
  // Null is no read (the #395 retry stand-in), so the card neither asks nor reports a failure.
  const selfAssessment = snapshot.selfAssessment === null ? null : selfAssessmentWait(snapshot.selfAssessment)
  return (
    <ScoreWaitCard
      copy={WAIT_COPY}
      sessionId={sessionId}
      stage={snapshot.scoringStage}
      phase={wait.phase}
      timedOut={!ready && wait.timedOut}
      onRefresh={wait.restart}
      selfAssessment={ready ? "ready" : selfAssessment}
      filmName={wait.filmName}
    />
  )
}
