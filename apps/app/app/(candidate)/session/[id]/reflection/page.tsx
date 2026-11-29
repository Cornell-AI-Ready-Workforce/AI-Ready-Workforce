import { connection } from "next/server"
import { redirect } from "next/navigation"

import { loadSelfReflection } from "@/actions/assessment-runs"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import { reflectionScorePending, selfAssessmentWait } from "@/components/candidate/wait-phase"
import { readParticipantSession, readWaitScenarioSlug, sessionTimeLimitMinutes } from "@/lib/aiw/session-time-limit"
import { waitFilmName } from "@/components/candidate/wait-film-name"

export const instant = false

// Control-arm self-reflection route (pilot RCT). Task 1 feedback is withheld for
// `self_reflection` participants; this step takes its place and gates Task 2.
// Same candidate-gated, device-bound read as the feedback route.
export default async function SessionReflectionPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  await connection()

  const { id } = await params
  const snapshot = await loadSelfReflection(id)

  if (snapshot.status?.next_attempt_session_id) {
    redirect(`/session/${snapshot.status.next_attempt_session_id}`)
  }

  // Treatment arms, or a Task 2 session: the feedback report is that sitting's surface.
  if (
    snapshot.state === "not_applicable" ||
    snapshot.status?.feedback_condition === "ai_feedback" ||
    snapshot.status?.feedback_condition === "ai_feedback_chat"
  ) {
    redirect(`/session/${id}/feedback`)
  }
  // Task 1 is still active: back to the workspace.
  if (snapshot.state === "not_submitted") {
    redirect(`/session/${id}`)
  }

  const status = snapshot.state === "ready" ? snapshot.status : null
  const scorePending = status !== null && reflectionScorePending(status)
  const handoff = status !== null && !scorePending && selfAssessmentWait(status.self_assessment) !== "rate"
  const session = handoff ? await readParticipantSession(id) : null
  const timeLimitMinutes = sessionTimeLimitMinutes(session)
  let scenarioSlug = handoff ? session?.scenario_slug ?? null : undefined
  if (scorePending) scenarioSlug = await readWaitScenarioSlug(id)
  return <SessionReflectionView snapshot={snapshot} timeLimitMinutes={timeLimitMinutes} filmName={waitFilmName(scenarioSlug)} />
}
