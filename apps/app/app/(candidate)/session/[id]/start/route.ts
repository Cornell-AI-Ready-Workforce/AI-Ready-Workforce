import { cookies } from "next/headers"
import { NextResponse } from "next/server"

import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { createAiwClientFromEnv } from "@/lib/aiw/client"
import {
  assessmentSessionCookieNames,
  sessionTokenMaxAgeSeconds,
} from "@/lib/aiw/assessment-session-cookies"
import { brandedLinkUnavailable } from "@/lib/aiw/link-unavailable"
import {
  logSessionUnavailable,
  SESSION_UNAVAILABLE_MESSAGE,
} from "@/lib/aiw/session-availability"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import { AiwApiError, type CandidateSession } from "@/lib/aiw/types"

const REDIRECT_PATH_PARAM = "next"
// Params that must never survive onto the candidate workspace URL — bootstrap
// identity/redirect inputs plus the `assessment` mode flag (see resolveDestination).
const FORBIDDEN_DESTINATION_PARAMS = new Set<string>([
  "candidate_id",
  "organization_id",
  "org_slug",
  "next",
  "assessment",
])
async function relayPreflightAcknowledgement({
  client,
  session,
  accessToken,
}: {
  client: ReturnType<typeof createAiwClientFromEnv>
  session: CandidateSession
  accessToken: string
}): Promise<Response | null> {
  if (session.policy.preflight_acknowledged === true) {
    return null
  }

  const assessmentType =
    typeof session.policy.assessment_type === "string"
      ? session.policy.assessment_type
      : null
  try {
    await client.ingestEvents(accessToken, session.id, [
      {
        event_type: "candidate_preflight_acknowledged",
        payload: {
          acknowledged_items: [
            "task_expectations",
            "ai_policy",
            "feedback_visibility",
          ],
          surface: "cowork_workspace",
          ...(assessmentType ? { assessment_type: assessmentType } : {}),
        },
      },
      { event_type: "preflight_completed", payload: { source: "entry_launch" } },
    ])
  } catch (error) {
    if (error instanceof AiwApiError) {
      return NextResponse.json(
        { detail: error.errorDetail },
        { status: error.status },
      )
    }
    throw error
  }
  return null
}

function resolveCandidateBootstrap(
  requestUrl: URL,
  client: ReturnType<typeof createAiwClientFromEnv>,
  cookieStore: Awaited<ReturnType<typeof cookies>>,
  requestedAssessment: boolean,
  sessionId: string,
) {
  const requestedCandidateId = requestUrl.searchParams.get("candidate_id")?.trim() ?? ""
  const requestedOrganizationId = requestUrl.searchParams.get("organization_id")?.trim() ?? ""
  const names = assessmentSessionCookieNames(sessionId)
  const candidateId = requestedCandidateId || (requestedAssessment
    ? cookieStore.get(names.candidateId)?.value ?? ""
    : client.config.candidateUserId)
  const organizationId = requestedOrganizationId || (requestedAssessment
    ? cookieStore.get(names.organizationId)?.value ?? ""
    : client.config.organizationId)
  const orgSlug = requestUrl.searchParams.get("org_slug")?.trim() || null
  return { candidateId, organizationId, orgSlug }
}

function readRequestedRedirectPath(searchParams: URLSearchParams): string | null {
  return searchParams.get(REDIRECT_PATH_PARAM)
}

function resolveCandidateDestinationPath(value: string | null, sessionId: string): string {
  const fallbackPath = `/session/${sessionId}`
  const rawPath = value?.trim() ?? ""
  if (!rawPath.startsWith("/")) {
    return fallbackPath
  }

  let parsed: URL
  try {
    parsed = new URL(rawPath, "http://aiw.local")
  } catch {
    return fallbackPath
  }
  if (parsed.origin !== "http://aiw.local") {
    return fallbackPath
  }

  if (parsed.pathname !== fallbackPath) {
    return fallbackPath
  }
  return `${parsed.pathname}${parsed.search}${parsed.hash}`
}

function resolveDestination(
  request: Request,
  requestUrl: URL,
  sessionId: string,
  attemptNumber: number | null,
): NextResponse {
  const host = request.headers.get("x-forwarded-host") ?? request.headers.get("host")
  if (!host) {
    return NextResponse.json({ detail: "Missing host header for session bootstrap redirect." }, { status: 500 })
  }
  const proto = request.headers.get("x-forwarded-proto") ?? "http"
  const destinationPath = resolveCandidateDestinationPath(readRequestedRedirectPath(requestUrl.searchParams), sessionId)
  const destination = new URL(destinationPath, `${proto}://${host}`)
  requestUrl.searchParams.forEach((value, key) => {
    if (FORBIDDEN_DESTINATION_PARAMS.has(key)) {
      return
    }
    destination.searchParams.set(key, value)
  })
  // Strip the forbidden params from the destination regardless of which URL carried
  // them: an allowed `next` path may embed them (e.g. next=/session/{id}?assessment=1),
  // and the forEach above only filters the OUTER request params. `assessment=1` in
  // particular is the assessment MODE flag (not an attempt counter);
  // leaving it on the workspace URL is decorative and misreads as "attempt 1".
  for (const key of FORBIDDEN_DESTINATION_PARAMS) {
    destination.searchParams.delete(key)
  }
  if (attemptNumber !== null) {
    // The honest current-attempt param, written after the strip so it always wins.
    destination.searchParams.set("attempt", String(attemptNumber))
  }
  return NextResponse.redirect(destination)
}

function sessionMatchesBootstrapIdentity(
  session: CandidateSession,
  candidateId: string,
  organizationId: string,
): boolean {
  return session.candidate_id === candidateId && session.organization_id === organizationId
}

function existingAssessmentAuthentication(
  sessionId: string,
  candidateId: string,
  organizationId: string,
  cookieStore: Awaited<ReturnType<typeof cookies>>,
): {
  accessToken: string
  expiresAt: string
  orgSlug: string | null
} | null {
  const names = assessmentSessionCookieNames(sessionId)
  const accessToken = cookieStore.get(names.token)?.value
  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value
  const boundCandidateId = cookieStore.get(
    names.candidateId,
  )?.value
  const boundOrganizationId = cookieStore.get(
    names.organizationId,
  )?.value
  const expiresAt = cookieStore.get(
    names.expiresAt,
  )?.value
  const maxAge = expiresAt
    ? sessionTokenMaxAgeSeconds(expiresAt)
    : null
  if (
    !accessToken ||
    boundSessionId !== sessionId ||
    !boundSignature ||
    !verifySessionBinding(boundSessionId, boundSignature) ||
    !boundCandidateId ||
    !boundOrganizationId ||
    boundCandidateId !== candidateId ||
    boundOrganizationId !== organizationId ||
    !expiresAt ||
    maxAge === null
  ) {
    return null
  }
  return {
    accessToken,
    expiresAt,
    orgSlug: cookieStore.get(names.orgSlug)?.value ?? null,
  }
}

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params
  const requestUrl = new URL(request.url)
  const launchUrl = new URL(`/session/${id}/launch`, requestUrl)
  launchUrl.search = requestUrl.search
  for (const key of ["candidate_id", "organization_id", "assessment", "org_slug"]) {
    launchUrl.searchParams.delete(key)
  }

  return new NextResponse(null, {
    status: 307,
    headers: { Location: `${launchUrl.pathname}${launchUrl.search}` },
  })
}

export async function POST(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params
  const requestUrl = new URL(request.url)

  try {
    const cookieStore = await cookies()
    const names = assessmentSessionCookieNames(id)
    const boundSessionId = cookieStore.get(names.sessionId)?.value
    const boundSignature = cookieStore.get(names.signature)?.value
    const requestedAssessment =
      requestUrl.searchParams.get("assessment") === "1" ||
      (boundSessionId === id && !!boundSignature && verifySessionBinding(boundSessionId, boundSignature))
    if (
      !requestedAssessment &&
      process.env.AIW_DEV_SESSION_TOKEN_MINT !== "1"
    ) {
      logSessionUnavailable(id)
      return NextResponse.json(
        { detail: SESSION_UNAVAILABLE_MESSAGE },
        { status: 403 },
      )
    }

    const client = createAiwClientFromEnv()
    const { candidateId, organizationId, orgSlug } =
      resolveCandidateBootstrap(requestUrl, client, cookieStore, requestedAssessment, id)

    const assessmentAuthentication = requestedAssessment
      ? existingAssessmentAuthentication(
          id,
          candidateId,
          organizationId,
          cookieStore,
        )
      : null
    if (requestedAssessment && !assessmentAuthentication) {
      return brandedLinkUnavailable({
        status: 401,
        redirectStatus: 303,
        sessionId: id,
      })
    }
    const tokenResp = requestedAssessment
      ? {
          access_token: assessmentAuthentication!.accessToken,
          expires_at: assessmentAuthentication!.expiresAt,
        }
      : await client.issueToken("candidate", candidateId, {
          organizationId,
          expiresInSeconds: 3600,
        })
    const effectiveOrgSlug =
      assessmentAuthentication?.orgSlug ?? orgSlug

    const sessionResponse = await fetch(
      `${client.config.baseUrl}/v1/sessions/${id}`,
      {
        headers: {
          Authorization: `Bearer ${tokenResp.access_token}`,
          "Content-Type": "application/json",
          ...(effectiveOrgSlug ? { "X-AIW-Org-Slug": effectiveOrgSlug } : {}),
        },
        cache: "no-store",
      },
    )

    if (!sessionResponse.ok) {
      const status = sessionResponse.status
      // Only genuine link-lifecycle failures (missing / used / expired link)
      // degrade to the branded page. Everything else — 403 forbidden, 429 rate
      // limit, 5xx server failures — is a real error surfaced explicitly with
      // actionable detail, never masked as "expired" (rule 6, no fallback).
      if (status === 401 || status === 404 || status === 410) {
        return brandedLinkUnavailable({
          status,
          redirectStatus: 303,
          sessionId: id,
        })
      }
      const body = await sessionResponse.json().catch(() => ({}))
      return NextResponse.json(
        { detail: body.detail ?? `Session could not be loaded (upstream status ${status}).` },
        { status },
      )
    }

    const session = (await sessionResponse.json()) as CandidateSession
    if (!sessionMatchesBootstrapIdentity(session, candidateId, organizationId)) {
      return NextResponse.json(
        { detail: "Session bootstrap identity mismatch." },
        { status: 403 },
      )
    }

    // The loaded session must agree with the requested assessment mode.
    const isAssessmentSession = session.policy.assessment_mode === "assessment"
    if (requestedAssessment && !isAssessmentSession) {
      return NextResponse.json(
        { detail: "assessment launch requested for a non-assessment session." },
        { status: 409 },
      )
    }
    if (isAssessmentSession && !requestedAssessment) {
      return NextResponse.json(
        { detail: "assessment sessions must be opened from the participant assessment link." },
        { status: 400 },
      )
    }
    if (!session.task_prompt || !session.task_prompt.trim()) {
      return NextResponse.json(
        { detail: "Session task prompt unavailable." },
        { status: 500 },
      )
    }
    if (requestedAssessment) {
      const relayError = await relayPreflightAcknowledgement({
        client,
        session,
        accessToken: tokenResp.access_token,
      })
      if (relayError) {
        return relayError
      }
    }
    const cookieMaxAge = sessionTokenMaxAgeSeconds(tokenResp.expires_at)
    if (cookieMaxAge === null) {
      return brandedLinkUnavailable({
        status: 401,
        redirectStatus: 303,
        sessionId: id,
      })
    }

    // Assessment sessions carry the current attempt in the workspace URL as an
    // honest `attempt` param; dev-minted sessions carry none.
    const attemptNumber = requestedAssessment
      ? typeof session.policy.attempt_index === "number" && session.policy.attempt_index >= 1
        ? session.policy.attempt_index
        : 1
      : null
    const redirect = resolveDestination(request, requestUrl, id, attemptNumber)
    if (redirect.status >= 400) {
      return redirect
    }
    await setAssessmentSessionCookies(redirect.cookies, {
      session_id: session.id,
      access_token: tokenResp.access_token,
      candidate_id: session.candidate_id,
      organization_id: session.organization_id,
      organization_slug: effectiveOrgSlug ?? request.headers.get("x-aiw-org-slug") ?? "",
      expires_at: tokenResp.expires_at,
    })
    return redirect
  } catch (error) {
    console.error("Candidate session bootstrap failed.", error)
    return NextResponse.json(
      { detail: "Session could not be started." },
      { status: 500 },
    )
  }
}
