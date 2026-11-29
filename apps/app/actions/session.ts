"use server"

import { cookies } from "next/headers"

import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError, type CandidateSession } from "@/lib/aiw/types"

export interface LoadSessionResult {
  session?: CandidateSession
  loadedAtMs?: number
  error?: string
}

async function fetchCandidateSession(
  client: ReturnType<typeof createAiwClientFromEnv>,
  sessionId: string,
  jwt: string,
  orgSlug: string | null,
): Promise<Response> {
  return fetch(`${client.config.baseUrl}/v1/sessions/${sessionId}`, {
    headers: {
      Authorization: `Bearer ${jwt}`,
      "Content-Type": "application/json",
      ...(orgSlug ? { "X-AIW-Org-Slug": orgSlug } : {}),
    },
    cache: "no-store",
  })
}

function authenticateCandidateAction(
  cookieStore: Awaited<ReturnType<typeof cookies>>,
  requestedSessionId: string,
): { jwt: string; orgSlug: string | null } | { error: string } {
  const names = assessmentSessionCookieNames(requestedSessionId)
  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value
  if (!boundSessionId || !boundSignature || !verifySessionBinding(boundSessionId, boundSignature)) {
    return { error: "Session binding is invalid. Please reload the page." }
  }
  if (boundSessionId !== requestedSessionId) {
    return { error: "Session mismatch. Please reload the page." }
  }
  const jwt = cookieStore.get(names.token)?.value
  if (!jwt) {
    return { error: "Session expired. Please reload the page." }
  }
  return {
    jwt,
    orgSlug: cookieStore.get(names.orgSlug)?.value ?? null,
  }
}

export async function loadSessionForCandidate(sessionId: string): Promise<LoadSessionResult> {
  try {
    const cookieStore = await cookies()
    const names = assessmentSessionCookieNames(sessionId)
    const boundSessionId = cookieStore.get(names.sessionId)?.value
    const boundSignature = cookieStore.get(names.signature)?.value
    if (!boundSessionId || !boundSignature || !verifySessionBinding(boundSessionId, boundSignature)) {
      return { error: "Session bootstrap missing or invalid. Open the candidate handoff link again." }
    }
    if (boundSessionId !== sessionId) {
      return {
        error: "Session mismatch. Open the candidate handoff link for this session.",
      }
    }

    const jwt = cookieStore.get(names.token)?.value
    const orgSlug = cookieStore.get(names.orgSlug)?.value ?? null
    if (!jwt) {
      return { error: "Session token missing. Open the candidate handoff link again." }
    }

    const client = createAiwClientFromEnv()
    const response = await fetchCandidateSession(client, sessionId, jwt, orgSlug)

    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      return { error: body.detail ?? `Failed to load session (${response.status})` }
    }

    const session = (await response.json()) as CandidateSession
    if (!session.task_prompt || !session.task_prompt.trim()) {
      return { error: "Session task prompt unavailable." }
    }

    return { session, loadedAtMs: Date.now() }
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error loading session"
    return { error: message }
  }
}

export interface SubmitSessionState {
  success: boolean
  error?: string
  redirectUrl?: string
  message?: string
}

export async function submitSession(
  prevState: SubmitSessionState,
  formData: FormData
): Promise<SubmitSessionState> {
  const sessionId = formData.get("session_id") as string
  const finalResponse = formData.get("final_response") as string
  const primaryDeliverableIdRaw = formData.get("primary_deliverable_id")
  const primaryDeliverableId =
    typeof primaryDeliverableIdRaw === "string" && primaryDeliverableIdRaw.trim().length > 0
      ? primaryDeliverableIdRaw.trim()
      : null

  try {
    const cookieStore = await cookies()
    const authentication = authenticateCandidateAction(cookieStore, sessionId)
    if ("error" in authentication) {
      return { success: false, error: authentication.error }
    }
    const { jwt, orgSlug } = authentication
    const client = createAiwClientFromEnv()

    const sessionResponse = await fetchCandidateSession(client, sessionId, jwt, orgSlug)
    if (!sessionResponse.ok) {
      if (sessionResponse.status === 401) {
        return { success: false, error: "Session expired. Please reload the page." }
      }
      const body = await sessionResponse.json().catch(() => ({}))
      return { success: false, error: body.detail ?? `Failed to load session (${sessionResponse.status})` }
    }

    const session = (await sessionResponse.json()) as CandidateSession
    const isEvidenceOnlySubmission =
      session.policy.assessment_mode === "assessment" &&
      session.policy.attempt_role === "baseline_evidence" &&
      session.policy.evidence_only_submission === true
    if (!isEvidenceOnlySubmission && (!finalResponse || finalResponse.trim().length < 10) && !primaryDeliverableId) {
      return { success: false, error: "Please write a response before submitting." }
    }

    const isAssessmentSession = session.policy.assessment_mode === "assessment"

    if (isAssessmentSession) {
      try {
        await client.preflightCandidateScoring(jwt, sessionId)
      } catch (error) {
        if (error instanceof AiwApiError && error.status === 401) {
          return { success: false, error: "Session expired. Please reload the page." }
        } else if (error instanceof AiwApiError) {
          return { success: false, error: error.errorDetail }
        } else {
          throw error
        }
      }
    }

    const submitPayload = {
      final_response: isEvidenceOnlySubmission ? "" : finalResponse,
      primary_deliverable_id: isEvidenceOnlySubmission ? null : primaryDeliverableId,
    }

    const submitOnce = (token: string) =>
      fetch(`${client.config.baseUrl}/v1/sessions/${sessionId}/submit`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          ...(orgSlug ? { "X-AIW-Org-Slug": orgSlug } : {}),
        },
        body: JSON.stringify(submitPayload),
        cache: "no-store",
      })

    const response = await submitOnce(jwt)

    if (!response.ok) {
      if (response.status === 401) {
        return { success: false, error: "Session expired. Please reload the page." }
      }
      const body = await response.json().catch(() => ({}))
      return { success: false, error: body.detail ?? `Submit failed (${response.status})` }
    }

    if (isAssessmentSession) {
      const submitted = (await response.json()) as { score_job_id?: unknown }
      const scoreJobId = submitted.score_job_id
      if (typeof scoreJobId !== "string" || !scoreJobId.trim()) {
        return { success: false, error: "Submit response did not include a scoring job." }
      }
      return {
        success: true,
        redirectUrl: `/session/${sessionId}/feedback?score_job_id=${encodeURIComponent(scoreJobId)}`,
        message: "Scoring started. Your private debrief will refresh until feedback is ready.",
      }
    }

    return { success: true }
  } catch (err) {
    const message = err instanceof Error ? err.message : "Unknown error"
    return { success: false, error: message }
  }
}

export interface CoworkSubmitActionResult {
  ok: boolean
  error?: string
  redirectUrl?: string
}

// Submit 409 contract. `error_code` is the machine discriminator; the candidate
// copy is owned here so a bare snake_case code can never reach the candidate.
// Lineage corruption and a missing frozen instrument are operator-class data
// problems, not candidate mistakes, so both read the same neutral sentence.
const COWORK_WORKSPACE_DATA_PROBLEM_ERROR =
  "Submission is unavailable due to a workspace data problem. Contact the program team."

function coworkSubmitConflictError(body: Record<string, unknown>): string | null {
  switch (body.error_code) {
    case "candidate_workspace_artifact_lineage_corrupt":
    case "candidate_workspace_instrument_unavailable":
      return COWORK_WORKSPACE_DATA_PROBLEM_ERROR
    default:
      return null
  }
}

/**
 * Submit a live Cowork Workspace session. The backend resolves the
 * candidate's persisted slot selections and assembles the canonical response;
 * the browser never supplies artifact content or chooses a second source of
 * truth at submit time.
 */
export async function submitCoworkSession(sessionId: string): Promise<CoworkSubmitActionResult> {
  try {
    const cookieStore = await cookies()
    const authentication = authenticateCandidateAction(cookieStore, sessionId)
    if ("error" in authentication) {
      return { ok: false, error: authentication.error }
    }
    const { jwt, orgSlug } = authentication
    const client = createAiwClientFromEnv()

    // Scoring preflight gates assessment submit (worker readiness).
    try {
      await client.preflightCandidateScoring(jwt, sessionId)
    } catch (error) {
      if (error instanceof AiwApiError && error.status === 401) {
        return { ok: false, error: "Session expired. Please reload the page." }
      } else if (error instanceof AiwApiError) {
        return { ok: false, error: error.errorDetail }
      } else {
        throw error
      }
    }

    const submitOnce = (token: string) =>
      fetch(`${client.config.baseUrl}/v1/sessions/${sessionId}/submit`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
          ...(orgSlug ? { "X-AIW-Org-Slug": orgSlug } : {}),
        },
        body: JSON.stringify({}),
        cache: "no-store",
      })

    const response = await submitOnce(jwt)

    if (!response.ok) {
      if (response.status === 401) {
        return { ok: false, error: "Session expired. Please reload the page." }
      }
      const body = await response.json().catch(() => ({}))
      if (response.status === 409) {
        const conflictError = coworkSubmitConflictError(body)
        if (conflictError) {
          return { ok: false, error: conflictError }
        }
      }
      return { ok: false, error: body.detail ?? `Submit failed (${response.status})` }
    }

    const submitted = (await response.json()) as { score_job_id?: unknown }
    const scoreJobId = submitted.score_job_id

    if (typeof scoreJobId !== "string" || !scoreJobId.trim()) {
      return { ok: false, error: "Submit response did not include a scoring job." }
    }

    // Workspace-native feedback route (D34): the candidate lands on the
    // Workspace's own feedback surface.
    // The feedback route polls the same score job (its visible job-running state).
    return {
      ok: true,
      redirectUrl: `/session/${sessionId}/feedback?score_job_id=${encodeURIComponent(scoreJobId)}`,
    }
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : "Unknown error submitting session" }
  }
}
