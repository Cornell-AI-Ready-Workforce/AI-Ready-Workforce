"use server"

import { cookies, headers } from "next/headers"

import { classifyActionError } from "@/lib/aiw/action-error"
import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { FEEDBACK_RETIRED_MESSAGE, isScoringProtocolRetired } from "@/lib/aiw/retired-score"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import {
  candidateSafeDebriefError,
  getScoringJobForSession,
  isTransientReadError,
  scoringStageOf,
  studyExitDestination,
  waitingSelfAssessment,
  type AssessmentDebriefSnapshot,
  type ScoringStage,
} from "@/lib/aiw/score-wait-read"
import {
  AiwApiError,
  type JobStatus,
  type FeedbackUsefulness,
  type SelfAssessmentRequest,
  type SelfAssessmentStatus,
  type SelfReflectionAnswers,
  type SelfReflectionStatus,
} from "@/lib/aiw/types"

function parseActionError(error: unknown): string {
  if (isScoringProtocolRetired(error)) return FEEDBACK_RETIRED_MESSAGE
  const parsed = classifyActionError(error)
  return parsed.errorCode ? `${parsed.errorCode}: ${parsed.errorDetail}` : parsed.errorDetail
}

// A loader failure that is not an API error shows the card's generic text, not its raw message.
function loaderError(error: unknown): string | null {
  const text = parseActionError(error) // Rethrows a navigation error.
  return error instanceof AiwApiError ? text : null
}

// The score job's stage, its lookup, the waiting self-assessment read and the retry classification live in lib/aiw/score-wait-read.ts.
export type { AssessmentDebriefSnapshot, ScoringStage, SelfAssessmentReadResult } from "@/lib/aiw/score-wait-read"

// WS19 P-3 (D88): a 409 "already recorded" is a success for the flat reaction
// step — the answer exists, so the caller collapses the step either way.
export interface FeedbackReactionActionState {
  ok: boolean
  error: string | null
}

export interface LaunchNextAssessmentAttemptState {
  ok: boolean
  error: string | null
  sessionStartUrl: string | null
  resumeUrl: string | null
}

// A next_attempt_start_url is ALWAYS a same-origin relative path from this known
// set. The launch result bootstraps through `/session/[id]/start`, which is not a
// next_attempt_start_url value and is intentionally NOT in this set.
const ALLOWED_NEXT_ATTEMPT_START_PATHS = new Set<string>(["/assessment/start"])

const INVALID_NEXT_ATTEMPT_LINK: LaunchNextAssessmentAttemptState = {
  ok: false,
  error: "Attempt launch link is missing or invalid. Refresh the debrief and try again.",
  sessionStartUrl: null,
  resumeUrl: null,
}

export async function launchNextAssessmentAttemptAction(startUrl: string): Promise<LaunchNextAssessmentAttemptState> {
  try {
    // Reject absolute URLs and protocol-relative ("//host/…") inputs outright
    // before parsing — only same-origin relative paths are valid. Then parse
    // against a sentinel origin and confirm the resolved origin stayed the
    // sentinel (defense-in-depth against backslash / embedded-origin tricks).
    if (!startUrl.startsWith("/") || startUrl.startsWith("//")) {
      return INVALID_NEXT_ATTEMPT_LINK
    }
    let parsedUrl: URL
    try {
      parsedUrl = new URL(startUrl, "http://aiw.local")
    } catch {
      return INVALID_NEXT_ATTEMPT_LINK
    }
    if (parsedUrl.origin !== "http://aiw.local" || !ALLOWED_NEXT_ATTEMPT_START_PATHS.has(parsedUrl.pathname)) {
      return INVALID_NEXT_ATTEMPT_LINK
    }
    const token = parsedUrl.searchParams.get("token")?.trim()
    if (!token) {
      return INVALID_NEXT_ATTEMPT_LINK
    }
    const client = createAiwClientFromEnv()
    const launch = await client.launchAssessment(
      token,
      forwardedClientIp(await headers()),
    )
    await setAssessmentSessionCookies(await cookies(), launch)
    return {
      ok: true,
      error: null,
      sessionStartUrl: launch.session_start_url,
      resumeUrl: launch.session_start_url,
    }
  } catch (error) {
    return {
      ok: false,
      error: parseActionError(error),
      sessionStartUrl: null,
      resumeUrl: null,
    }
  }
}

function validateAssessmentSessionBinding(
  cookieStore: Awaited<ReturnType<typeof cookies>>,
  sessionId: string,
): { error: string } | null {
  const names = assessmentSessionCookieNames(sessionId)
  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value
  if (!boundSessionId || !boundSignature || !verifySessionBinding(boundSessionId, boundSignature)) {
    return {
      error:
        "This assessment debrief is only available from the original participant link on this device.",
    }
  }
  if (boundSessionId !== sessionId) {
    return {
      error: "Session mismatch. Reopen the assessment link for this participant.",
    }
  }
  return null
}

async function pendingDebrief(
  read: ReturnType<typeof waitingSelfAssessment>,
  fields: { error: string | null; scoringStage: ScoringStage | null; scenarioSlug?: string | null },
): Promise<AssessmentDebriefSnapshot> {
  const selfAssessment = await read
  if (selfAssessment === "transient") {
    const { scenarioSlug } = fields
    return scenarioSlug === undefined ? RETRYABLE_DEBRIEF : { ...RETRYABLE_DEBRIEF, scenarioSlug }
  }
  return { state: "pending", debrief: null, selfAssessment, participantId: null, organizationId: null, ...fields }
}

const RETIRED_DEBRIEF: AssessmentDebriefSnapshot = {
  state: "retired", debrief: null, selfAssessment: null,
  participantId: null, organizationId: null, error: FEEDBACK_RETIRED_MESSAGE,
}
// Its text is the not-ready text, so a raw code never reaches the card at the cap.
const RETRYABLE_DEBRIEF: AssessmentDebriefSnapshot = {
  state: "error", debrief: null, selfAssessment: null,
  participantId: null, organizationId: null, error: candidateSafeDebriefError(null), retryable: true,
}

export async function loadAssessmentDebrief(
  sessionId: string,
  scoreJobId?: string | null,
): Promise<AssessmentDebriefSnapshot> {
  let client: ReturnType<typeof createAiwClientFromEnv> | null = null
  let jwt: string | null = null
  try {
    const cookieStore = await cookies()
    const bindingError = validateAssessmentSessionBinding(cookieStore, sessionId)
    if (bindingError) {
      return {
        state: "error",
        debrief: null,
        selfAssessment: null,
        participantId: null,
        organizationId: null,
        ...bindingError,
      }
    }

    const names = assessmentSessionCookieNames(sessionId)
    const participantId = cookieStore.get(names.candidateId)?.value ?? null
    const organizationId = cookieStore.get(names.organizationId)?.value ?? null
    if (!participantId || !organizationId) {
      return {
        state: "error",
        debrief: null,
        selfAssessment: null,
        participantId: null,
        organizationId: null,
        error: "Assessment identity is missing. Reopen the assessment link.",
      }
    }

    jwt = cookieStore.get(names.token)?.value ?? null
    if (!jwt) {
      return {
        state: "error",
        debrief: null,
        selfAssessment: null,
        participantId,
        organizationId,
        error:
          "This assessment debrief is only available from the original participant link on this device.",
      }
    }
    client = createAiwClientFromEnv()

    const debrief = await client.getAssessmentDebrief(jwt, sessionId)
    return {
      state: "ready",
      debrief,
      selfAssessment: null,
      participantId,
      organizationId,
      error: null,
      scoringStage: null,
    }
  } catch (error) {
    if (isScoringProtocolRetired(error)) return RETIRED_DEBRIEF
    if (error instanceof AiwApiError && error.status === 409) {
      // Control arm, Task 1: feedback is withheld by design, so this is not a
      // scoring wait — route to the self-reflection step instead of polling a
      // job that will never publish a debrief here.
      if (error.errorDetail === "feedback_withheld") {
        return {
          state: "withheld",
          debrief: null,
          selfAssessment: null,
          participantId: null,
          organizationId: null,
          error: null,
          reflectionPath: `/session/${sessionId}/reflection`,
        }
      }
      const studyExit = error.errorDetail === "study_exit"
      if ((error.errorDetail === "self_assessment_required" || studyExit) && client && jwt) {
        try {
          const selfAssessment = await client.getSelfAssessment(jwt, sessionId)
          return {
            state: "self_assessment",
            debrief: null,
            selfAssessment,
            studyExitUrl: studyExit ? studyExitDestination(selfAssessment, sessionId) : undefined,
            participantId: null,
            organizationId: null,
            error: null,
            scoringStage: null,
          }
        } catch (readError) {
          if (isScoringProtocolRetired(readError)) return RETIRED_DEBRIEF
          const message = loaderError(readError)
          if (studyExit && (isTransientReadError(readError) || !(readError instanceof AiwApiError))) {
            return {
              state: "error", debrief: null, selfAssessment: null, studyExitReadFailed: true,
              participantId: null, organizationId: null, error: null,
            }
          }
          if (isTransientReadError(readError)) return RETRYABLE_DEBRIEF
          return {
            state: "error", debrief: null, selfAssessment: null,
            participantId: null, organizationId: null, error: message,
          }
        }
      }
      const selfAssessment = waitingSelfAssessment(client, jwt, sessionId)
      let stage: ScoringStage | null = null
      if (client && jwt) {
        let job: JobStatus | null = null
        try {
          job = await getScoringJobForSession(client, jwt, sessionId, scoreJobId)
        } catch (jobError) {
          // A session read can freeze an expired attempt and create its score job.
          if (jobError instanceof AiwApiError && jobError.status === 404) {
            try {
              const session = await client.getSession(jwt, sessionId)
              const timeboxState = session.timebox_state
              if (
                timeboxState === "expired" ||
                session.status !== "active"
              ) {
                return pendingDebrief(selfAssessment, { error: null, scoringStage: null, scenarioSlug: session.scenario_slug })
              }
            } catch (sessionError) {
              // Any other session read failure falls through to today's error result.
              if (isTransientReadError(sessionError)) return RETRYABLE_DEBRIEF
            }
          }
          if (isTransientReadError(jobError)) return RETRYABLE_DEBRIEF
          return {
            state: "error",
            debrief: null,
            selfAssessment: null,
            participantId: null,
            organizationId: null,
            error: candidateSafeDebriefError(null),
          }
        }
        stage = scoringStageOf(job)
        if (job && job.status === "failed_permanent") {
          return {
            state: "error",
            debrief: null,
            selfAssessment: null,
            participantId: null,
            organizationId: null,
            error: candidateSafeDebriefError(job.error_detail ?? job.last_error_detail),
          }
        }
        if (job && job.status === "completed") {
          return pendingDebrief(selfAssessment, {
            error: "Scoring completed and the private debrief is being published. Refresh this page shortly.",
            scoringStage: stage,
          })
        }
      }
      return pendingDebrief(selfAssessment, {
        error: "Live feedback is still being prepared. Refresh this page after the scoring job completes.",
        scoringStage: stage,
      })
    }
    if (isTransientReadError(error)) return RETRYABLE_DEBRIEF
    return {
      state: "error",
      debrief: null,
      selfAssessment: null,
      participantId: null,
      organizationId: null,
      error: loaderError(error),
    }
  }
}

// ADR 0026 D103: record the candidate's answer to the usefulness question, in
// both arms. Same device/link binding as the debrief read. The backend's 409
// "feedback_reaction_already_recorded" is treated as success — a revisit that
// re-submits still ends with the step collapsed.
export async function submitFeedbackReactionAction(
  sessionId: string,
  usefulness: FeedbackUsefulness,
): Promise<FeedbackReactionActionState> {
  try {
    const cookieStore = await cookies()
    const bindingError = validateAssessmentSessionBinding(cookieStore, sessionId)
    if (bindingError) {
      return { ok: false, error: bindingError.error }
    }
    const names = assessmentSessionCookieNames(sessionId)
    const jwt = cookieStore.get(names.token)?.value ?? null
    if (!jwt) {
      return {
        ok: false,
        error: "This assessment is only available from the original participant link on this device.",
      }
    }
    const client = createAiwClientFromEnv()
    await client.submitFeedbackReaction(jwt, sessionId, { usefulness })
    return { ok: true, error: null }
  } catch (error) {
    if (
      error instanceof AiwApiError &&
      error.status === 409 &&
      error.errorDetail === "feedback_reaction_already_recorded"
    ) {
      return { ok: true, error: null }
    }
    return { ok: false, error: parseActionError(error) }
  }
}

// Between-task self-reflection (pilot RCT). Same device/link binding as the
// debrief read. The two 409s the route acts on are surfaced as their own states
// so the page can redirect instead of rendering a dead end: `not_applicable`
// (a Task 2 session — the feedback report is the right surface) and
// `not_submitted` (Task 1 is still active — the workspace is). `retired` is final (L541-2).
// A transient read (isTransientReadError) is a retryable `error` with no raw
// detail; it names the route's session for the wait card that stands in.
export type SelfReflectionSnapshot =
  | {
      state: "ready" | "not_applicable" | "not_submitted" | "retired" | "error"
      status: SelfReflectionStatus | null
      error: string | null
      retryable?: never
    }
  | { state: "error"; status: null; error: null; retryable: true; sessionId: string }

export async function loadSelfReflection(sessionId: string): Promise<SelfReflectionSnapshot> {
  try {
    const cookieStore = await cookies()
    const bindingError = validateAssessmentSessionBinding(cookieStore, sessionId)
    if (bindingError) {
      return { state: "error", status: null, ...bindingError }
    }
    const names = assessmentSessionCookieNames(sessionId)
    const jwt = cookieStore.get(names.token)?.value ?? null
    if (!jwt) {
      return {
        state: "error",
        status: null,
        error:
          "This assessment is only available from the original participant link on this device.",
      }
    }
    const client = createAiwClientFromEnv()
    const status = await client.getSelfReflection(jwt, sessionId)
    return { state: "ready", status, error: null }
  } catch (error) {
    if (isScoringProtocolRetired(error)) return { state: "retired", status: null, error: FEEDBACK_RETIRED_MESSAGE }
    if (error instanceof AiwApiError && error.status === 409) {
      if (error.errorDetail === "self_reflection_not_applicable") {
        return { state: "not_applicable", status: null, error: null }
      }
      if (error.errorDetail === "session_not_submitted") {
        return { state: "not_submitted", status: null, error: null }
      }
    }
    if (isTransientReadError(error)) return { state: "error", status: null, error: null, retryable: true, sessionId }
    return { state: "error", status: null, error: loaderError(error) }
  }
}

export interface SelfReflectionActionState {
  ok: boolean
  /** The server's canonical record on success — never the submitted draft. */
  status: SelfReflectionStatus | null
  error: string | null
}

// A 409 "self_reflection_already_recorded" is a success: the reflection exists,
// so the candidate still moves on to Task 2. It is NOT evidence that this
// submission is what was recorded — a stale tab or a lost response can reach it
// with different text — so the already-recorded path re-reads the canonical
// record and returns that, and the caller renders the server's answers.
export async function submitSelfReflectionAction(
  sessionId: string,
  answers: SelfReflectionAnswers,
): Promise<SelfReflectionActionState> {
  let client: ReturnType<typeof createAiwClientFromEnv> | null = null
  let jwt: string | null = null
  try {
    const cookieStore = await cookies()
    const bindingError = validateAssessmentSessionBinding(cookieStore, sessionId)
    if (bindingError) {
      return { ok: false, status: null, error: bindingError.error }
    }
    const names = assessmentSessionCookieNames(sessionId)
    jwt = cookieStore.get(names.token)?.value ?? null
    if (!jwt) {
      return {
        ok: false,
        status: null,
        error: "This assessment is only available from the original participant link on this device.",
      }
    }
    client = createAiwClientFromEnv()
    const status = await client.submitSelfReflection(jwt, sessionId, answers)
    return { ok: true, status, error: null }
  } catch (error) {
    if (
      client &&
      jwt &&
      error instanceof AiwApiError &&
      error.status === 409 &&
      error.errorDetail === "self_reflection_already_recorded"
    ) {
      try {
        const status = await client.getSelfReflection(jwt, sessionId)
        return { ok: true, status, error: null }
      } catch (readError) {
        return { ok: false, status: null, error: parseActionError(readError) }
      }
    }
    return { ok: false, status: null, error: parseActionError(error) }
  }
}

export interface SelfAssessmentActionState {
  ok: boolean
  status: SelfAssessmentStatus | null
  error: string | null
}

// Keep the reflection action's binding and retry behavior for this separate write-once record.
export async function submitSelfAssessmentAction(
  sessionId: string,
  answers: SelfAssessmentRequest,
): Promise<SelfAssessmentActionState> {
  let client: ReturnType<typeof createAiwClientFromEnv> | null = null
  let jwt: string | null = null
  try {
    const cookieStore = await cookies()
    const bindingError = validateAssessmentSessionBinding(cookieStore, sessionId)
    if (bindingError) {
      return { ok: false, status: null, error: bindingError.error }
    }
    const names = assessmentSessionCookieNames(sessionId)
    jwt = cookieStore.get(names.token)?.value ?? null
    if (!jwt) {
      return {
        ok: false,
        status: null,
        error: "This assessment is only available from the original participant link on this device.",
      }
    }
    client = createAiwClientFromEnv()
    const status = await client.submitSelfAssessment(jwt, sessionId, answers)
    return { ok: true, status, error: null }
  } catch (error) {
    if (
      client &&
      jwt &&
      error instanceof AiwApiError &&
      error.status === 409 &&
      error.errorDetail === "self_assessment_already_recorded"
    ) {
      try {
        const status = await client.getSelfAssessment(jwt, sessionId)
        return { ok: true, status, error: null }
      } catch (readError) {
        return { ok: false, status: null, error: parseActionError(readError) }
      }
    }
    return { ok: false, status: null, error: parseActionError(error) }
  }
}
