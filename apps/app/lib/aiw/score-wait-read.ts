import type { createAiwClientFromEnv } from "@/lib/aiw/client"
import { AiwTransportError } from "@/lib/aiw/transport-error"
import { AiwApiError, type AssessmentDebrief, type JobStatus, type SelfAssessmentStatus } from "@/lib/aiw/types"

// Server helpers of the score-wait reads on /feedback and /reflection
// (actions/assessment-runs.ts).

// C-B1, C-B2: the one retry classification of those reads. A 5xx or a
// transport failure (AiwTransportError, set by the API client) is transient:
// the page keeps what it shows and its polls retry the read. Every other error,
// a configuration or programming TypeError included, is final.
export function isTransientReadError(error: unknown): boolean {
  return error instanceof AiwApiError ? error.status >= 500 : error instanceof AiwTransportError
}

export type SelfAssessmentReadResult = SelfAssessmentStatus | { state: "error"; study_exit?: never }

export function studyExitDestination(status: SelfAssessmentStatus, sessionId: string): string | undefined {
  if (!status.study_exit || status.session_id !== sessionId || status.attempt_index !== 2 ||
    status.required === Boolean(status.recorded)) {
    throw new Error("invalid_study_exit")
  }
  const { score_state: state, overall_score_out_of_5: score } = status
  if (!status.recorded) {
    if (state != null || score != null) throw new Error("invalid_study_exit")
    return undefined
  }
  if (state === "ready") {
    if (score == null || !Number.isInteger(score) || score < 1 || score > 5) throw new Error("invalid_study_score")
  } else if ((state !== "pending" && state !== "failed") || score != null) {
    throw new Error("invalid_study_score")
  }
  const url = status.completion_redirect_url
  if (!url || !url.startsWith("https://") || !URL.canParse(url)) throw new Error("invalid_study_redirect")
  return url
}

export interface AssessmentDebriefSnapshot {
  /**
   * `withheld` is the control arm (feedback_condition="self_reflection") on
   * Task 1: there is no AI feedback to show, so the route sends the candidate to
   * the self-reflection step instead. Distinct from `pending`, which means the
   * feedback exists but is not scored yet. `retired` is final (L541-2).
   */
  state: "ready" | "pending" | "self_assessment" | "withheld" | "retired" | "error"
  debrief: AssessmentDebrief | null
  selfAssessment: SelfAssessmentReadResult | null
  participantId: string | null
  organizationId: string | null
  error: string | null
  /** Absent whenever the job did not report a recognized stage. */
  scoringStage?: ScoringStage | null
  /** Set only on `withheld`. */
  reflectionPath?: string | null
  studyExitUrl?: string
  studyExitReadFailed?: true
  /** Set only on an `error` from a transient read (isTransientReadError): the view keeps polling (issue #395). */
  retryable?: true
  // Undefined means the loader does not know the slug for this render.
  scenarioSlug?: string | null
}

// Coarse candidate-facing phase of the scoring job, read from the score-job
// status endpoint's `stage` field. Anything else (including an older API that
// omits the field) resolves to null — the surface then shows the first phase
// live rather than inventing progress.
export type ScoringStage = "evaluating" | "summarizing" | "reviewing"

const SCORING_STAGES = new Set<string>(["evaluating", "summarizing", "reviewing"])

export function scoringStageOf(job: JobStatus | null): ScoringStage | null {
  const stage = job?.stage
  return stage && SCORING_STAGES.has(stage) ? stage : null
}

export async function getScoringJobForSession(
  client: ReturnType<typeof createAiwClientFromEnv>,
  jwt: string,
  sessionId: string,
  scoreJobId?: string | null,
): Promise<JobStatus | null> {
  const normalizedScoreJobId = scoreJobId?.trim()
  if (normalizedScoreJobId) {
    const byId = await client.getJobStatus(jwt, normalizedScoreJobId)
    if (byId?.target_type === "session" && byId.target_id === sessionId) {
      return byId
    }
  }
  // Reopened links can omit the job id or retain a job from another session.
  return client.getSessionScoringJob(jwt, sessionId)
}

// The self-assessment read beside the scoring-job read during the wait. A
// transient failure is a sentinel, not a rejection, because the caller awaits
// this read after the job read.
export async function waitingSelfAssessment(
  client: ReturnType<typeof createAiwClientFromEnv> | null,
  jwt: string | null,
  sessionId: string,
): Promise<SelfAssessmentStatus | { state: "error" } | "transient"> {
  if (!client || !jwt) return { state: "error" }
  try {
    return await client.getSelfAssessment(jwt, sessionId)
  } catch (error) {
    return isTransientReadError(error) ? "transient" : { state: "error" }
  }
}

export function candidateSafeDebriefError(error: string | null | undefined): string {
  const detail = error?.trim()
  if (!detail) return "Your feedback isn't ready for this session yet."
  const lower = detail.toLowerCase()
  if (
    lower.includes("provider_") ||
    lower.includes("litellm") ||
    lower.includes("certificate") ||
    lower.includes("ssl")
  ) {
    return "Your feedback couldn't be generated. Your facilitator can retry it — there's nothing you need to do."
  }
  return detail
}
