import { cookies } from "next/headers"

import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { CANDIDATE_REQUEST_FAILED_MESSAGE } from "@/lib/aiw/candidate-client"
import { FEEDBACK_RETIRED_MESSAGE, SCORING_PROTOCOL_RETIRED } from "@/lib/aiw/retired-score"
import { verifySessionBinding } from "@/lib/aiw/session-binding"
import { candidateUpstreamFetch, withCandidateTelemetry } from "@/lib/telemetry-server"

type CandidateRouteParams = { sessionId: string } & Record<string, string>

const CANDIDATE_SERVICE_UNAVAILABLE = "The assessment service is temporarily unavailable. Try again."

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value)
}

function upstreamErrorCode(payload: unknown): string | null {
  if (!isRecord(payload)) return null
  const direct = payload.error_code
  if (typeof direct === "string" && /^[a-z0-9_]+$/.test(direct)) return direct
  const detail = payload.detail
  if (!isRecord(detail)) return null
  const nested = detail.error_code
  return typeof nested === "string" && /^[a-z0-9_]+$/.test(nested) ? nested : null
}

function unavailableResponse(requestId: string, status: 502 | 503 | 504): Response {
  return Response.json(
    {
      detail: CANDIDATE_SERVICE_UNAVAILABLE,
      error_code: "candidate_service_unavailable",
      request_id: requestId,
    },
    { status, headers: { "X-Request-Id": requestId } },
  )
}

function logProxyFailure(
  requestId: string,
  failure: "configuration" | "transport" | "timeout" | "upstream" | "invalid_response",
  upstreamStatus?: number,
): void {
  console.error("Candidate proxy failure", { requestId, failure, upstreamStatus })
}

function candidateErrorResponse(
  requestId: string,
  status: number,
  payload: unknown,
  isArtifactSave: boolean,
): Response {
  let detail = CANDIDATE_REQUEST_FAILED_MESSAGE
  let errorCode = "candidate_request_failed"
  const extra: Record<string, unknown> = {}
  const upstreamCode = upstreamErrorCode(payload)

  if (status === 400 || status === 422) {
    detail = "The workspace request is invalid."
    errorCode = "candidate_request_invalid"
    // L346: a message may attach source files only; the candidate can fix the tray.
    if (
      isRecord(payload) &&
      [payload.error_code, payload.error_detail, payload.detail].includes("workspace_attachment_not_source")
    ) {
      detail = "That file can’t be attached. Attach a file from Sources and send again."
      errorCode = "workspace_attachment_not_source"
    }
  } else if (status === 401) {
    detail = "Candidate session expired. Reopen your emailed assessment link."
    errorCode = "candidate_session_expired"
  } else if (status === 403) {
    detail = "This workspace request is not allowed."
    errorCode = "candidate_request_forbidden"
  } else if (status === 404) {
    detail = "The requested workspace item was not found."
    errorCode = "candidate_item_not_found"
  } else if (status === 503 && upstreamCode === "assistant_turn_provider_unavailable") {
    detail = "The AI Assistant couldn’t respond. Try again."
    errorCode = upstreamCode
  } else if (status === 409 && isRecord(payload)) {
    if (upstreamCode) {
      errorCode = upstreamCode
    }
    if (payload.detail === "feedback_withheld" || payload.detail === "self_assessment_required" || payload.detail === "study_exit") {
      errorCode = payload.detail
    }
    // L541-2: the stored score is retired. The state is final; the raw detail
    // names the protocol, so the candidate gets the fixed message instead.
    if (errorCode === SCORING_PROTOCOL_RETIRED) {
      detail = FEEDBACK_RETIRED_MESSAGE
    }
    if (errorCode === "stale_base_revision") {
      detail = "The file changed since you started editing."
      if (isRecord(payload.current_revision)) {
        extra.current_revision = payload.current_revision
      }
    }
    if (isArtifactSave) {
      for (const field of ["error_detail", "rule", "element_id", "op_kind", "current_revision"]) {
        if (Object.hasOwn(payload, field)) {
          extra[field] = payload[field]
        }
      }
    }
    // WS19 P-2/P-3: the attempt-deadline 409 carries the generic "conflict"
    // error_code but names itself in error_detail/detail. Preserve a stable
    // discriminator so the workspace can route the candidate to the submitted
    // /feedback state instead of surfacing this as a raw workspace error.
    if (
      payload.error_detail === "candidate_session_time_expired" ||
      payload.detail === "candidate_session_time_expired"
    ) {
      errorCode = "candidate_session_time_expired"
    }
    if (
      payload.error_detail === "candidate_workspace_deliverable_artifact_ineligible" ||
      payload.detail === "candidate_workspace_deliverable_artifact_ineligible"
    ) {
      errorCode = "candidate_workspace_deliverable_artifact_ineligible"
    }
    if (
      payload.error_detail === "candidate_workspace_conversation_malformed" ||
      payload.detail === "candidate_workspace_conversation_malformed"
    ) {
      errorCode = "candidate_workspace_conversation_malformed"
    }
  }

  return Response.json(
    { detail, error_code: errorCode, request_id: requestId, ...extra },
    { status, headers: { "X-Request-Id": requestId } },
  )
}

function requiredBackendBaseUrl(): string {
  const value = process.env.AIW_API_BASE_URL
  if (!value || !value.trim()) {
    throw new Error("Missing required environment variable: AIW_API_BASE_URL")
  }
  return value.trim().replace(/\/$/, "")
}

async function readRequestBody(request: Request): Promise<ArrayBuffer | undefined> {
  if (request.method === "GET" || request.method === "HEAD") {
    return undefined
  }

  const requestBody = await request.arrayBuffer()
  return requestBody.byteLength > 0 ? requestBody : undefined
}

async function proxyCandidateSessionRequest(args: {
  request: Request
  sessionId: string
  subPath: string
}): Promise<Response> {
  const { request, sessionId, subPath } = args
  const cookieStore = await cookies()
  const requestId = crypto.randomUUID()
  let backendBaseUrl: string

  try {
    backendBaseUrl = requiredBackendBaseUrl()
  } catch {
    logProxyFailure(requestId, "configuration")
    return unavailableResponse(requestId, 503)
  }

  const names = assessmentSessionCookieNames(sessionId)
  const jwt = cookieStore.get(names.token)?.value
  if (!jwt) {
    return Response.json(
      { detail: "Reopen your emailed assessment link." },
      { status: 401 },
    )
  }

  if (request.method === "POST" || request.method === "PATCH" || request.method === "PUT" || request.method === "DELETE") {
    const csrfHeader = request.headers.get("X-CSRF-Token")
    const csrfCookie = cookieStore.get(names.csrf)?.value

    if (!csrfHeader || !csrfCookie || csrfHeader !== csrfCookie) {
      return Response.json({ detail: "CSRF token mismatch" }, { status: 403 })
    }
  }

  const boundSessionId = cookieStore.get(names.sessionId)?.value
  const boundSignature = cookieStore.get(names.signature)?.value

  if (!boundSessionId || !boundSignature || !verifySessionBinding(boundSessionId, boundSignature)) {
    return Response.json({ detail: "Session binding is invalid" }, { status: 401 })
  }

  if (boundSessionId !== sessionId) {
    return Response.json({ detail: "Session mismatch" }, { status: 403 })
  }

  const requestUrl = new URL(request.url)
  const resource = subPath === "debrief" || subPath === "self-assessment" ? "assessment-sessions" : "sessions"
  const backendPath = `/v1/${resource}/${encodeURIComponent(sessionId)}/${subPath.replace(/^\/+/, "")}`
  const isConditionalPoll = request.method === "GET" && [
    "workspace/progress", "workspace/conversation", "workspace/artifacts",
    "debrief", "scoring-job", "self-assessment", "feedback-chat",
  ].includes(subPath)
  const headers: Record<string, string> = {
    Authorization: `Bearer ${jwt}`,
    "X-Request-Id": requestId,
  }
  const ifNoneMatch = request.headers.get("If-None-Match")
  if (isConditionalPoll && ifNoneMatch) {
    headers["If-None-Match"] = ifNoneMatch
  }
  const orgSlug = cookieStore.get(names.orgSlug)?.value ?? null
  if (orgSlug) {
    headers["X-AIW-Org-Slug"] = orgSlug
  }
  const contentType = request.headers.get("Content-Type")
  if (contentType) {
    headers["Content-Type"] = contentType
  }

  const idempotencyKey = request.headers.get("Idempotency-Key")
  if (idempotencyKey) {
    headers["Idempotency-Key"] = idempotencyKey
  }

  let body: ArrayBuffer | undefined
  try {
    body = await readRequestBody(request)
  } catch {
    return Response.json({ detail: "Request body could not be read." }, { status: 400 })
  }
  let backendResponse: Response
  const signal = request.method === "GET"
    ? AbortSignal.any([request.signal, AbortSignal.timeout(15000)])
    : undefined
  try {
    backendResponse = await candidateUpstreamFetch(`${backendBaseUrl}${backendPath}${requestUrl.search}`, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      signal,
    })
  } catch {
    if (request.signal.aborted) return unavailableResponse(requestId, 502)
    if (signal?.aborted && signal.reason?.name === "TimeoutError") {
      logProxyFailure(requestId, "timeout")
      return unavailableResponse(requestId, 504)
    }
    logProxyFailure(requestId, "transport")
    return unavailableResponse(requestId, 502)
  }

  const responseHeaders: Record<string, string> = { "X-Request-Id": requestId }
  if (isConditionalPoll) {
    for (const name of ["ETag", "Cache-Control"]) {
      const value = backendResponse.headers.get(name)
      if (value) responseHeaders[name] = value
    }
  }
  if (backendResponse.status === 204 || (isConditionalPoll && backendResponse.status === 304)) {
    return new Response(null, { status: backendResponse.status, headers: responseHeaders })
  }

  let responseBody: unknown
  if (subPath === "events" && !backendResponse.ok && backendResponse.status < 500) {
    logProxyFailure(requestId, "upstream", backendResponse.status)
  }
  try {
    responseBody = await backendResponse.json()
  } catch {
    if (request.signal.aborted) return unavailableResponse(requestId, 502)
    // Fetch resolves at headers; apply the same deadline to the body read.
    if (signal?.aborted && signal.reason?.name === "TimeoutError") {
      logProxyFailure(requestId, "timeout")
      return unavailableResponse(requestId, 504)
    }
    logProxyFailure(requestId, "invalid_response", backendResponse.status)
    return unavailableResponse(requestId, 502)
  }

  if (
    backendResponse.status >= 500 &&
    !(
      backendResponse.status === 503 &&
      upstreamErrorCode(responseBody) === "assistant_turn_provider_unavailable"
    )
  ) {
    logProxyFailure(requestId, "upstream", backendResponse.status)
    return unavailableResponse(requestId, 502)
  }

  if (!backendResponse.ok) {
    return candidateErrorResponse(
      requestId,
      backendResponse.status,
      responseBody,
      request.method === "POST" && /^workspace\/artifacts\/[^/]+\/revisions$/.test(subPath),
    )
  }

  return Response.json(responseBody, {
    status: backendResponse.status,
    headers: responseHeaders,
  })
}

export function createCandidateRouteHandler<P extends CandidateRouteParams = CandidateRouteParams>(
  subPath: string | ((params: P) => string),
) {
  return async (request: Request, { params }: { params: Promise<P> }): Promise<Response> => {
    const routeParams = await params
    const resolvedSubPath = typeof subPath === "function" ? subPath(routeParams) : subPath

    return withCandidateTelemetry(request, () => proxyCandidateSessionRequest({
      request,
      sessionId: routeParams.sessionId,
      subPath: resolvedSubPath,
    }))
  }
}
