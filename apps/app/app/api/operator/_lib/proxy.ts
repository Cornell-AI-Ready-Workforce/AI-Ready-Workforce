import type {
  AssignedScenario,
  AuthTokenResponse,
  OperatorAssessmentRun,
  OperatorAssessmentRunList,
  OperatorOrganizationActivity,
  OperatorOrganizationActivityRead,
  OperatorOrganizationRecentSession,
  OperatorSession,
  OperatorSpendByOrganization,
  OperatorSpendDaily,
  OperatorSpendMetric,
  OperatorSpendResponse,
  OperatorTenantFanoutResponse,
  OperatorTenantRead,
  OperatorTenantReadError,
  OperatorTenantUsage,
  SloProbeResult,
} from "@/lib/aiw/types"
import { parseAssignedScenario } from "@/app/api/operator/_lib/assigned-scenario"
import { isDateTime, isInteger, isRecord, parseNullable, type JsonRecord } from "@/app/api/operator/_lib/validate"

// BFF for the platform-operator surface (WS17 R7b). Each exported handler owns
// one fixed upstream path. Credentials are forwarded for one request only and
// are never included in logs, response bodies, or cacheable responses.

type OperatorOperation =
  | "mint"
  | "organization"
  | "organizationActivity"
  | "assessmentRuns"
  | "researchExport"
  | "organizations"
  | "candidateData"
  | "session"
  | "spend"

const RESPONSE_HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
  "Content-Type": "application/json",
}

function jsonResponse(body: unknown, status: number, requestId: string): Response {
  return Response.json(body, {
    status,
    headers: { ...RESPONSE_HEADERS, "X-Request-Id": requestId },
  })
}

function proxyError(
  requestId: string,
  status: number,
  code: string,
  detail: string,
): Response {
  return jsonResponse({ code, detail }, status, requestId)
}

function parseAuthTokenResponse(value: unknown): AuthTokenResponse | null {
  if (
    !isRecord(value) ||
    typeof value.access_token !== "string" ||
    typeof value.token_type !== "string" ||
    typeof value.expires_at !== "string" ||
    Number.isNaN(Date.parse(value.expires_at)) ||
    typeof value.kid !== "string"
  ) {
    return null
  }
  return {
    access_token: value.access_token,
    token_type: value.token_type,
    expires_at: value.expires_at,
    kid: value.kid,
  }
}

function parseOperatorSession(value: unknown): OperatorSession | null {
  if (
    !isRecord(value) ||
    typeof value.subject !== "string" ||
    typeof value.actor_type !== "string"
  ) {
    return null
  }
  return { subject: value.subject, actor_type: value.actor_type }
}

function parseProbe(value: unknown): SloProbeResult | null {
  if (
    !isRecord(value) ||
    typeof value.status !== "string" ||
    !isInteger(value.latency_ms) ||
    !isRecord(value.detail)
  ) {
    return null
  }
  return {
    status: value.status,
    latency_ms: value.latency_ms,
    detail: value.detail,
  }
}

function parseUsage(value: unknown): OperatorTenantUsage | null {
  if (
    !isRecord(value) ||
    value.window_days !== 30 ||
    !isInteger(value.sessions, 0) ||
    !isInteger(value.emails_sent, 0) ||
    !isInteger(value.reports_available, 0)
  ) {
    return null
  }
  return {
    window_days: 30,
    sessions: value.sessions,
    emails_sent: value.emails_sent,
    reports_available: value.reports_available,
  }
}

function parseReadError(value: unknown): OperatorTenantReadError | null {
  if (!isRecord(value) || typeof value.code !== "string" || typeof value.detail !== "string") {
    return null
  }
  return { code: value.code, detail: value.detail }
}


function parseTenant(value: unknown): OperatorTenantRead | null {
  if (
    !isRecord(value) ||
    typeof value.organization_id !== "string" ||
    typeof value.slug !== "string" ||
    typeof value.name !== "string" ||
    typeof value.kind !== "string" ||
    !(
      value.isolation_tier === null ||
      value.isolation_tier === "shared" ||
      value.isolation_tier === "isolated_data" ||
      value.isolation_tier === "dedicated"
    ) ||
    !(value.status === "available" || value.status === "unavailable" || value.status === "error")
  ) {
    return null
  }

  if (
    [value.allowed_email_domain, value.created_at, value.last_activity_at].some((field) => field !== undefined && field !== null && typeof field !== "string") ||
    [value.staff_count, value.entered_count, value.completed_count].some((field) => field !== undefined && field !== null && !isInteger(field, 0)) ||
    ![undefined, null, "active", "suspended", "archived"].includes(value.organization_status as string | null | undefined) ||
    (value.assigned_scenario_count !== undefined && !isInteger(value.assigned_scenario_count, 0)) ||
    (value.assigned_scenarios !== undefined && !Array.isArray(value.assigned_scenarios)) ||
    (value.portal_activity_error !== undefined && value.portal_activity_error !== null && !parseReadError(value.portal_activity_error))
  ) return null

  const assignedScenarios = (value.assigned_scenarios as unknown[] | undefined)?.map(parseAssignedScenario)
  if (assignedScenarios?.some((scenario) => scenario === null)) return null
  const health = parseNullable(value.health, parseProbe)
  const usage = parseNullable(value.usage, parseUsage)
  const error = parseNullable(value.error, parseReadError)
  if (health === false || usage === false || error === false) {
    return null
  }

  return {
    ...(value.assigned_scenario_count !== undefined ? { assigned_scenario_count: value.assigned_scenario_count as number } : {}),
    ...(assignedScenarios !== undefined ? { assigned_scenarios: assignedScenarios as AssignedScenario[] } : {}),
    ...(value.allowed_email_domain !== undefined ? { allowed_email_domain: value.allowed_email_domain as string | null } : {}),
    ...(value.created_at !== undefined ? { created_at: value.created_at as string | null } : {}),
    ...(value.organization_status !== undefined
      ? { organization_status: value.organization_status as OperatorTenantRead["organization_status"] }
      : {}),
    ...(value.staff_count !== undefined ? { staff_count: value.staff_count as number | null } : {}),
    ...(value.entered_count !== undefined ? { entered_count: value.entered_count as number | null } : {}),
    ...(value.completed_count !== undefined ? { completed_count: value.completed_count as number | null } : {}),
    ...(value.last_activity_at !== undefined ? { last_activity_at: value.last_activity_at as string | null } : {}),
    ...(value.portal_activity_error !== undefined ? { portal_activity_error: parseReadError(value.portal_activity_error) } : {}),
    organization_id: value.organization_id,
    slug: value.slug,
    name: value.name,
    kind: value.kind,
    isolation_tier: value.isolation_tier,
    status: value.status,
    health,
    usage,
    error,
  }
}

function parseOrganizations(value: unknown): OperatorTenantFanoutResponse | null {
  if (
    !isRecord(value) ||
    !Array.isArray(value.items) ||
    !isInteger(value.total, 0) ||
    !isInteger(value.offset, 0) ||
    !isInteger(value.limit, 1, 100)
  ) {
    return null
  }
  const items = value.items.map(parseTenant)
  if (items.some((item) => item === null)) {
    return null
  }
  return {
    items: items as OperatorTenantRead[],
    total: value.total,
    offset: value.offset,
    limit: value.limit,
  }
}

function parseOrganizationRecentSession(
  value: unknown,
): OperatorOrganizationRecentSession | null {
  if (
    !isRecord(value) ||
    typeof value.id !== "string" ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
      value.id,
    ) ||
    typeof value.status !== "string" ||
    value.status === "" ||
    !(
      value.review_status === "awaiting_review" ||
      value.review_status === "in_review" ||
      value.review_status === "review_complete"
    ) ||
    !(value.last_scored_at === null || isDateTime(value.last_scored_at)) ||
    !isDateTime(value.created_at) ||
    !(value.score_status === null || value.score_status === "scoring_protocol_retired")
  ) {
    return null
  }
  return {
    id: value.id,
    status: value.status,
    review_status: value.review_status,
    last_scored_at: value.last_scored_at,
    created_at: value.created_at,
    score_status: value.score_status,
  }
}

function parseOrganizationActivity(value: unknown): OperatorOrganizationActivity | null {
  if (
    !isRecord(value) ||
    !isInteger(value.active_cases, 0) ||
    !isInteger(value.awaiting_review, 0) ||
    !isInteger(value.in_flight_jobs, 0) ||
    !isInteger(value.scored_session_count, 0) ||
    !Array.isArray(value.recent_sessions)
  ) {
    return null
  }
  const recentSessions = value.recent_sessions.map(parseOrganizationRecentSession)
  if (recentSessions.some((item) => item === null)) {
    return null
  }
  return {
    active_cases: value.active_cases,
    awaiting_review: value.awaiting_review,
    in_flight_jobs: value.in_flight_jobs,
    scored_session_count: value.scored_session_count,
    recent_sessions: recentSessions as OperatorOrganizationRecentSession[],
  }
}

function parseOrganizationActivityRead(
  value: unknown,
): OperatorOrganizationActivityRead | null {
  if (
    !isRecord(value) ||
    typeof value.organization_id !== "string" ||
    !(value.status === "available" || value.status === "unavailable" || value.status === "error")
  ) {
    return null
  }
  const activity = parseNullable(value.activity, parseOrganizationActivity)
  const error = parseNullable(value.error, parseReadError)
  const available = value.status === "available"
  if (
    activity === false ||
    error === false ||
    (available && (activity === null || error !== null)) ||
    (!available && (activity !== null || error === null))
  ) {
    return null
  }
  return {
    organization_id: value.organization_id,
    status: value.status,
    activity,
    error,
  }
}

function isUuid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
      value,
    )
  )
}

function parseOperatorAssessmentRun(value: unknown): OperatorAssessmentRun | null {
  if (
    !isRecord(value) ||
    !isUuid(value.id) ||
    typeof value.title !== "string" ||
    value.title === "" ||
    !(value.status === "draft" || value.status === "active" || value.status === "closed") ||
    !isDateTime(value.created_at) ||
    !isDateTime(value.updated_at)
  ) {
    return null
  }
  return {
    id: value.id,
    title: value.title,
    status: value.status,
    created_at: value.created_at,
    updated_at: value.updated_at,
  }
}

function parseOperatorAssessmentRuns(value: unknown): OperatorAssessmentRunList | null {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    return null
  }
  const items = value.items.map(parseOperatorAssessmentRun)
  if (items.some((item) => item === null)) {
    return null
  }
  return { items: items as OperatorAssessmentRun[] }
}

function isMoney(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^(?:0|[1-9]\d{0,29})(?:\.\d{1,10})?$/.test(value)
  )
}

function isUtcDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return false
  }
  const parsed = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(parsed.valueOf()) && parsed.toISOString().startsWith(value)
}

function isSpendMetric(value: unknown): value is OperatorSpendMetric {
  return (
    isRecord(value) &&
    isMoney(value.spend_usd) &&
    isInteger(value.input_tokens, 0) &&
    isInteger(value.output_tokens, 0) &&
    isInteger(value.calls, 0) &&
    isInteger(value.unpriced_calls, 0)
  )
}

function isSpendOrganization(value: unknown): value is OperatorSpendByOrganization {
  if (
    !isRecord(value) ||
    typeof value.organization_id !== "string" ||
    typeof value.slug !== "string" ||
    typeof value.name !== "string"
  ) {
    return false
  }
  return value.status === "available"
    ? isSpendMetric(value.metric) && value.error === null
    : value.status === "error" && value.metric === null && parseReadError(value.error) !== null
}

function isSpendDaily(value: unknown, categories: string[]): value is OperatorSpendDaily {
  if (
    !isRecord(value) ||
    !isUtcDate(value.date) ||
    !isSpendMetric(value.total) ||
    !isRecord(value.by_category)
  ) {
    return false
  }
  const byCategory = value.by_category
  return (
    Object.keys(byCategory).length === categories.length &&
    categories.every((category) => isSpendMetric(byCategory[category]))
  )
}

function parseSpend(value: unknown): OperatorSpendResponse | null {
  if (
    !isRecord(value) ||
    !isRecord(value.period) ||
    !(value.period.days === 7 || value.period.days === 30 || value.period.days === 90) ||
    !isUtcDate(value.period.from_date) ||
    !isUtcDate(value.period.to_date) ||
    value.period.timezone !== "America/New_York" ||
    value.pricing_basis !== "list_price_estimate" ||
    !Array.isArray(value.categories) ||
    !value.categories.every((category) => typeof category === "string" && category.length > 0) ||
    new Set(value.categories).size !== value.categories.length ||
    !isRecord(value.total) ||
    !isInteger(value.total.missing_attribution_rejections, 0) ||
    !isSpendMetric(value.total) ||
    !Array.isArray(value.by_category) ||
    !Array.isArray(value.by_model) ||
    !Array.isArray(value.by_organization) ||
    !Array.isArray(value.daily)
  ) {
    return null
  }
  const categories: string[] = value.categories
  const knownCategories = ["assistant", "scoring", "feedback", "transcription", "generation"]
  const orderedCategories = [
    ...knownCategories.filter((category) => categories.includes(category)),
    ...categories.filter((category) => !knownCategories.includes(category)).sort(),
  ]
  if (
    categories.some((category, index) => category !== orderedCategories[index]) ||
    value.by_category.length !== categories.length ||
    !value.by_category.every((item) =>
      isRecord(item) &&
      typeof item.category === "string" &&
      categories.includes(item.category) &&
      isSpendMetric(item),
    ) ||
    new Set(value.by_category.map((item) => item.category)).size !== categories.length ||
    !value.by_model.every((item) =>
      isRecord(item) &&
      (item.model_id === null || typeof item.model_id === "string") &&
      isSpendMetric(item),
    ) ||
    !value.by_organization.every(isSpendOrganization) ||
    value.daily.length !== value.period.days
  ) {
    return null
  }
  const fromDate = Date.parse(`${value.period.from_date}T00:00:00Z`)
  if (
    !value.daily.every((day, index) =>
      isSpendDaily(day, categories) &&
      day.date === new Date(fromDate + index * 86_400_000).toISOString().slice(0, 10),
    ) ||
    value.daily[value.daily.length - 1].date !== value.period.to_date
  ) {
    return null
  }
  return value as OperatorSpendResponse
}

function backendBaseUrl(): string {
  const configured = process.env.AIW_API_BASE_URL?.trim()
  if (!configured) {
    throw new Error("Missing AIW_API_BASE_URL")
  }

  const parsed = new URL(configured)
  if (
    (parsed.protocol !== "http:" && parsed.protocol !== "https:") ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash
  ) {
    throw new Error("Invalid AIW_API_BASE_URL")
  }
  return configured.replace(/\/$/, "")
}

function logFailure(requestId: string, operation: OperatorOperation, cause: unknown): void {
  const detail = operation === "researchExport"
    ? cause instanceof Error ? `${cause.name}: network error`
      : typeof cause === "string" && /^(upstream status \d{3}|invalid successful response|network error)$/.test(cause)
        ? cause : "network error"
    : cause instanceof Error ? `${cause.name}: ${cause.message}` : String(cause)
  console.error("Operator proxy failure", { requestId, operation, detail })
}

function sanitizedUpstreamError(
  operation: OperatorOperation,
  upstreamStatus: number,
  requestId: string,
): Response {
  if (operation === "spend" && upstreamStatus === 503) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_spend_unavailable",
      "Operator spend data is temporarily unavailable.",
    )
  }
  if (operation === "researchExport" && upstreamStatus === 503) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_research_export_unavailable",
      "Research export is temporarily unavailable.",
    )
  }
  if (upstreamStatus >= 500 || upstreamStatus < 400) {
    return proxyError(
      requestId,
      502,
      "operator_upstream_unreachable",
      "Operator API is unavailable.",
    )
  }
  if (upstreamStatus === 401) {
    return operation === "mint"
      ? proxyError(
          requestId,
          401,
          "invalid_operator_credentials",
          "Invalid email or password.",
        )
      : proxyError(
          requestId,
          401,
          "operator_session_expired",
          "Operator session expired.",
        )
  }
  if (upstreamStatus === 400 || upstreamStatus === 422) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }
  if (upstreamStatus === 403) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_access_denied",
      "Operator access denied.",
    )
  }
  if (operation === "mint" && upstreamStatus === 404) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_mint_unavailable",
      "Operator sign-in is unavailable.",
    )
  }
  if (
    (operation === "organization" ||
      operation === "organizationActivity" ||
      operation === "assessmentRuns") &&
    upstreamStatus === 404
  ) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_organization_not_found",
      "Organization not found.",
    )
  }
  if (operation === "researchExport" && upstreamStatus === 404) {
    return proxyError(
      requestId,
      upstreamStatus,
      "operator_research_export_not_found",
      "Research export not found.",
    )
  }
  return proxyError(
    requestId,
    upstreamStatus,
    "operator_request_failed",
    "Operator request failed.",
  )
}

async function fetchValidated<T>(args: {
  requestId: string
  operation: OperatorOperation
  url: string
  init: RequestInit
  validate: (value: unknown) => T | null
}): Promise<Response> {
  let upstream: Response
  try {
    upstream = await fetch(args.url, {
      ...args.init,
      cache: "no-store",
      redirect: "error",
    })
  } catch (error) {
    logFailure(args.requestId, args.operation, error)
    return proxyError(
      args.requestId,
      502,
      "operator_upstream_unreachable",
      "Operator API is unavailable.",
    )
  }

  if (!upstream.ok) {
    if (upstream.status >= 500 || upstream.status < 400) {
      logFailure(args.requestId, args.operation, `upstream status ${upstream.status}`)
    }
    return args.operation === "researchExport"
      ? researchExportError(upstream, args.requestId)
      : sanitizedUpstreamError(args.operation, upstream.status, args.requestId)
  }

  let value: unknown
  try {
    value = await upstream.json()
  } catch (error) {
    logFailure(args.requestId, args.operation, args.operation === "researchExport" ? "invalid successful response" : error)
    return proxyError(
      args.requestId,
      502,
      "operator_upstream_invalid_response",
      "Operator API returned an invalid response.",
    )
  }
  const validated = args.validate(value)
  if (!validated) {
    logFailure(args.requestId, args.operation, "invalid successful response")
    return proxyError(
      args.requestId,
      502,
      "operator_upstream_invalid_response",
      "Operator API returned an invalid response.",
    )
  }
  return jsonResponse(validated, upstream.status, args.requestId)
}

function bearerToken(request: Request): string | null {
  const authorization = request.headers.get("Authorization")
  return authorization && /^Bearer \S+$/.test(authorization) ? authorization : null
}

function authenticatedRead(
  request: Request,
  requestId: string,
  operation:
    | "organization"
    | "organizationActivity"
    | "assessmentRuns"
    | "researchExport"
    | "organizations"
    | "candidateData"
    | "session"
    | "spend",
): { authorization: string; baseUrl: string } | Response {
  const authorization = bearerToken(request)
  if (!authorization) {
    return proxyError(
      requestId,
      401,
      "operator_sign_in_required",
      "Operator sign-in required.",
    )
  }

  try {
    return { authorization, baseUrl: backendBaseUrl() }
  } catch (error) {
    logFailure(requestId, operation, error)
    return proxyError(
      requestId,
      500,
      "operator_api_unconfigured",
      "Operator API is not configured.",
    )
  }
}

function validOrganizationId(value: string): boolean {
  return value.length >= 1 && value.length <= 100 && !/[\u0000-\u001F\u007F/]/.test(value)
}

async function forwardOperatorOrganizationRead<T>(args: {
  request: Request
  organizationId: string
  operation: "organization" | "organizationActivity"
  suffix: string
  validate: (value: unknown) => T | null
}): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(args.request, requestId, args.operation)
  if (authenticated instanceof Response) {
    return authenticated
  }
  if (!validOrganizationId(args.organizationId)) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }
  const pathId = encodeURIComponent(args.organizationId)
  return fetchValidated({
    requestId,
    operation: args.operation,
    url: `${authenticated.baseUrl}/v1/operator/organizations/${pathId}${args.suffix}`,
    init: {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    },
    validate: args.validate,
  })
}

export async function forwardOperatorOrganization(
  request: Request,
  organizationId: string,
): Promise<Response> {
  return forwardOperatorOrganizationRead({
    request,
    organizationId,
    operation: "organization",
    suffix: "",
    validate: parseTenant,
  })
}

export async function forwardOperatorOrganizationActivity(
  request: Request,
  organizationId: string,
): Promise<Response> {
  return forwardOperatorOrganizationRead({
    request,
    organizationId,
    operation: "organizationActivity",
    suffix: "/activity",
    validate: parseOrganizationActivityRead,
  })
}

export async function forwardOperatorAssessmentRuns(
  request: Request,
  organizationId: string,
): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "assessmentRuns")
  if (authenticated instanceof Response) {
    return authenticated
  }
  if (!validOrganizationId(organizationId)) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }
  return fetchValidated({
    requestId,
    operation: "assessmentRuns",
    url: `${authenticated.baseUrl}/v1/operator/organizations/${encodeURIComponent(organizationId)}/assessment-runs`,
    init: {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    },
    validate: parseOperatorAssessmentRuns,
  })
}

export async function forwardOperatorResearchExport(
  request: Request,
  organizationId: string,
  runId: string,
  kind: string,
): Promise<Response> {
  return forwardResearchExport(request, organizationId, runId, { kind })
}

export async function forwardOperatorResearchExportJob(
  request: Request,
  organizationId: string,
  runId: string,
  jobId: string,
  download = false,
): Promise<Response> {
  return forwardResearchExport(request, organizationId, runId, { jobId, download })
}

async function researchExportError(upstream: Response, requestId: string): Promise<Response> {
  let value: unknown
  try {
    value = await upstream.json()
  } catch {
    return sanitizedUpstreamError("researchExport", upstream.status, requestId)
  }
  if (isRecord(value)) {
    if (upstream.status === 503 && value.error_code === "research_export_storage_unavailable") {
      return proxyError(requestId, 503, "research_export_storage_unavailable",
        "Configure the object storage bucket and API/worker storage permissions before exporting.")
    }
    if (upstream.status === 409 && value.error_code === "research_export_not_ready") {
      return proxyError(requestId, 409, "research_export_not_ready",
        "Research export is not completed. Check the job status before downloading.")
    }
    if (upstream.status === 410 && value.error_code === "research_export_expired") {
      return proxyError(requestId, 410, "research_export_expired",
        "Research export expired. Submit a new export job.")
    }
  }
  return sanitizedUpstreamError("researchExport", upstream.status, requestId)
}

async function forwardResearchExport(
  request: Request,
  organizationId: string,
  runId: string,
  resource: { kind: string } | { jobId: string; download: boolean },
): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "researchExport")
  if (authenticated instanceof Response) return authenticated
  const submitting = "kind" in resource
  if (!validOrganizationId(organizationId) || !isUuid(runId) ||
    (submitting ? !(resource.kind === "raw" || resource.kind === "derived") : !isUuid(resource.jobId))) {
    return proxyError(requestId, 400, "operator_request_invalid", "Operator request is invalid.")
  }
  const path = submitting ? resource.kind : `jobs/${resource.jobId}${resource.download ? "/download" : ""}`
  const url = `${authenticated.baseUrl}/v1/operator/organizations/${encodeURIComponent(organizationId)}/assessment-runs/${runId}/research-export/${path}`
  const init: RequestInit = {
    method: submitting ? "POST" : "GET",
    headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    cache: "no-store",
    redirect: "error",
  }
  if (submitting || !resource.download) {
    return fetchValidated({
      requestId, operation: "researchExport", url, init,
      validate: (value) => {
        if (!isRecord(value) || !isUuid(value.job_id) ||
          !(value.kind === "raw" || value.kind === "derived") ||
          !["pending", "running", "retrying", "completed", "failed_permanent"].includes(String(value.status))) return null
        const accepted = { job_id: value.job_id, kind: value.kind, status: value.status }
        if (submitting) return value.kind === resource.kind ? accepted : null
        if (value.job_id !== resource.jobId ||
          !(value.error_code === null || (typeof value.error_code === "string" && /^[a-z0-9_]{1,128}$/.test(value.error_code))) ||
          !(value.filename === null || value.filename === `assessment-run-${runId}-research-${value.kind}.zip`)) return null
        return { ...accepted, error_code: value.error_code, filename: value.filename }
      },
    })
  }

  let upstream: Response
  try {
    upstream = await fetch(url, init)
  } catch (error) {
    logFailure(requestId, "researchExport", error)
    return proxyError(requestId, 502, "operator_upstream_unreachable", "Operator API is unavailable.")
  }
  if (!upstream.ok) {
    if (upstream.status >= 500 || upstream.status < 400) {
      logFailure(requestId, "researchExport", `upstream status ${upstream.status}`)
    }
    return researchExportError(upstream, requestId)
  }
  const contentType = upstream.headers.get("Content-Type")?.split(";", 1)[0].trim()
  const sha256 = upstream.headers.get("X-Export-Sha256") ?? ""
  const disposition = upstream.headers.get("Content-Disposition") ?? ""
  const validDisposition = ["raw", "derived"].some((kind) =>
    disposition === `attachment; filename="assessment-run-${runId}-research-${kind}.zip"`)
  if (contentType !== "application/zip" || !/^[a-f0-9]{64}$/.test(sha256) || !validDisposition || !upstream.body) {
    await upstream.body?.cancel()
    logFailure(requestId, "researchExport", "invalid successful response")
    return proxyError(requestId, 502, "operator_upstream_invalid_response", "Operator API returned an invalid response.")
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "Cache-Control": "private, no-store, max-age=0",
      "Content-Type": "application/zip",
      "Content-Disposition": disposition,
      "X-Export-Sha256": sha256,
      "X-Request-Id": requestId,
    },
  })
}

export async function forwardOperatorSession(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "session")
  if (authenticated instanceof Response) {
    return authenticated
  }
  return fetchValidated({
    requestId,
    operation: "session",
    url: `${authenticated.baseUrl}/v1/operator/session`,
    init: {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    },
    validate: parseOperatorSession,
  })
}

function pagination(request: Request): { offset: number; limit: number } | null {
  const searchParams = new URL(request.url).searchParams
  if (searchParams.getAll("offset").length > 1 || searchParams.getAll("limit").length > 1) {
    return null
  }
  const offsetValue = searchParams.get("offset")
  const limitValue = searchParams.get("limit")
  if (
    (offsetValue !== null && !/^\d+$/.test(offsetValue)) ||
    (limitValue !== null && !/^\d+$/.test(limitValue))
  ) {
    return null
  }
  const offset = offsetValue === null ? 0 : Number(offsetValue)
  const limit = limitValue === null ? 100 : Number(limitValue)
  if (!isInteger(offset, 0) || !isInteger(limit, 1, 100)) {
    return null
  }
  return { offset, limit }
}

export async function forwardOperatorOrganizations(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "organizations")
  if (authenticated instanceof Response) {
    return authenticated
  }
  const page = pagination(request)
  if (!page) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }
  const search = new URLSearchParams({
    offset: String(page.offset),
    limit: String(page.limit),
  })
  return fetchValidated({
    requestId,
    operation: "organizations",
    url: `${authenticated.baseUrl}/v1/operator/organizations?${search.toString()}`,
    init: {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    },
    validate: parseOrganizations,
  })
}

export async function forwardOperatorSpend(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "spend")
  if (authenticated instanceof Response) {
    return authenticated
  }
  const searchParams = new URL(request.url).searchParams
  const days = searchParams.get("days")
  if (
    searchParams.getAll("days").length > 1 ||
    (days !== null && !["7", "30", "90"].includes(days))
  ) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "days must be a single value: 7, 30, or 90.",
    )
  }
  const query = days === null ? "" : `?days=${days}`
  return fetchValidated({
    requestId,
    operation: "spend",
    url: `${authenticated.baseUrl}/v1/operator/spend${query}`,
    init: {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
    },
    validate: parseSpend,
  })
}

export async function forwardOperatorCandidateData(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID()
  const authenticated = authenticatedRead(request, requestId, "candidateData")
  if (authenticated instanceof Response) {
    return authenticated
  }

  let upstream: Response
  try {
    upstream = await fetch(`${authenticated.baseUrl}/v1/operator/candidate-data.zip`, {
      method: "GET",
      headers: { Authorization: authenticated.authorization, "X-Request-Id": requestId },
      cache: "no-store",
      redirect: "error",
    })
  } catch (error) {
    logFailure(requestId, "candidateData", error)
    return proxyError(
      requestId,
      502,
      "operator_upstream_unreachable",
      "Operator API is unavailable.",
    )
  }
  if (!upstream.ok) {
    if (upstream.status >= 500 || upstream.status < 400) {
      logFailure(requestId, "candidateData", `upstream status ${upstream.status}`)
    }
    return sanitizedUpstreamError("candidateData", upstream.status, requestId)
  }
  if (upstream.headers.get("Content-Type")?.split(";", 1)[0].trim() !== "application/zip") {
    logFailure(requestId, "candidateData", "invalid successful response")
    return proxyError(
      requestId,
      502,
      "operator_upstream_invalid_response",
      "Operator API returned an invalid response.",
    )
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "Cache-Control": "private, no-store, max-age=0",
      "Content-Type": "application/zip",
      "Content-Disposition": 'attachment; filename="aiw-candidate-data.zip"',
      "X-Request-Id": requestId,
    },
  })
}

export async function forwardOperatorMint(request: Request): Promise<Response> {
  const requestId = crypto.randomUUID()
  let payload: unknown
  try {
    payload = await request.json()
  } catch {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }
  if (!isRecord(payload)) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }

  const email = typeof payload.email === "string" ? payload.email.trim().toLowerCase() : ""
  const password = typeof payload.password === "string" ? payload.password : ""
  const expiresInSeconds = payload.expiresInSeconds
  if (
    !email ||
    email.length > 255 ||
    !password ||
    password.length > 1024 ||
    (expiresInSeconds !== undefined && !isInteger(expiresInSeconds, 1))
  ) {
    return proxyError(
      requestId,
      400,
      "operator_request_invalid",
      "Operator request is invalid.",
    )
  }

  let baseUrl: string
  try {
    baseUrl = backendBaseUrl()
  } catch (error) {
    logFailure(requestId, "mint", error)
    return proxyError(
      requestId,
      500,
      "operator_api_unconfigured",
      "Operator API is not configured.",
    )
  }

  const body: JsonRecord = { email, password }
  if (expiresInSeconds !== undefined) {
    body.expires_in_seconds = expiresInSeconds
  }
  return fetchValidated({
    requestId,
    operation: "mint",
    url: `${baseUrl}/v1/auth/operator-token`,
    init: {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Request-Id": requestId,
      },
      body: JSON.stringify(body),
    },
    validate: parseAuthTokenResponse,
  })
}
