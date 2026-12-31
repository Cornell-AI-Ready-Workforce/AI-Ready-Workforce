import { connection } from "next/server"
import { redirect } from "next/navigation"
import { loadAssessmentDebrief } from "@/actions/assessment-runs"
import { FeedbackDisplayBoundary } from "@/components/candidate/feedback-display-report"
import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { readParticipantSession, readWaitScenarioSlug, sessionTimeLimitMinutes } from "@/lib/aiw/session-time-limit"
import { waitFilmName } from "@/components/candidate/wait-film-name"

export const instant = false

// Workspace-native candidate feedback route (ADR 0014 D34). The Cowork Workspace
// submit redirects here after scoring is enqueued; the surface consumes the same
// candidate-gated debrief data (loadAssessmentDebrief) and polls the score job in
// its own visible pending state. This is the uniform assessment feedback route.
export default async function SessionFeedbackPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>
  searchParams: Promise<{ score_job_id?: string }>
}) {
  await connection()

  const [{ id }, { score_job_id }] = await Promise.all([params, searchParams])
  const snapshot = await loadAssessmentDebrief(id, score_job_id)
  if (snapshot.studyExitUrl) redirect(snapshot.studyExitUrl)
  if (snapshot.debrief?.next_attempt_session_id) {
    redirect(`/session/${snapshot.debrief.next_attempt_session_id}`)
  }
  // Control arm on Task 1: there is no feedback to render — the self-reflection
  // step is the surface that gates Task 2.
  if (snapshot.state === "withheld" && snapshot.reflectionPath) {
    redirect(snapshot.reflectionPath)
  }
  const handoff = !snapshot.retryable && snapshot.state === "ready" && snapshot.debrief?.next_attempt_start_url
  const session = handoff ? await readParticipantSession(id) : null
  const timeLimitMinutes = sessionTimeLimitMinutes(session)
  let scenarioSlug = snapshot.scenarioSlug
  if (handoff) {
    scenarioSlug = session?.scenario_slug ?? null
  } else if (!snapshot.retryable && snapshot.state === "pending" && scenarioSlug === undefined) {
    scenarioSlug = await readWaitScenarioSlug(id)
  }
  return (
    <FeedbackDisplayBoundary
      sessionId={id}
      feedbackInstanceId={snapshot.state === "ready" ? (snapshot.debrief?.feedback_instance_id ?? null) : null}
    >
      <SessionFeedbackView sessionId={id} snapshot={snapshot} timeLimitMinutes={timeLimitMinutes} filmName={waitFilmName(scenarioSlug)} />
    </FeedbackDisplayBoundary>
  )
}
