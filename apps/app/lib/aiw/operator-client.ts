// Browser-side client for the platform-operator read surface (WS17 R7b).
//
// The operator JWT lives in sessionStorage ONLY (never localStorage or a
// cookie). The password is used once at sign-in and never persisted.

import type {
  AssignedScenario,
  AuthTokenResponse,
  ConditionAssignment,
  EmployeeUploadBatch,
  FeedbackCondition,
  OperatorAssessmentRunList,
  OperatorOrganizationActivityRead,
  OperatorOrgView,
  OperatorSession,
  OperatorSpendDays,
  OperatorSpendResponse,
  OperatorTenantFanoutResponse,
  OperatorTenantRead,
  OrgCreateRequest,
  OrgCreateResponse,
  OrgDashboardResponse,
  OrgEntryConfig,
  OrgStaffCreateRequest,
  OrgStaffCreateResponse,
  OrgStaffListResponse,
  OrgUpdateRequest,
  OrgUpdateResponse,
  ResearchExportJob,
  ResearchExportJobStart,
  ResearchExportKind,
  ScenarioRead,
  ScenarioRegistrationRequest,
  StaffSetupLinkResponse,
} from "@/lib/aiw/types"

const OPERATOR_SESSION_STORAGE_KEY = "aiw.operator.session"

/** Root for every operator query; use it to purge cross-tenant data at logout. */
export const OPERATOR_QUERY_KEY = ["operator"] as const

/** Max page size the backend accepts on the fan-out (contracts.py: le=100). */
export const OPERATOR_ORG_MAX_LIMIT = 100

export type StoredOperatorSession =
  | { status: "signed_out" }
  | { status: "expired" }
  | { status: "invalid" }
  | { status: "active"; token: string; expiresAt: string }

export class OperatorApiError extends Error {
  status: number
  errorCode: string
  errorDetail: string
  /** 1-based data row of an invalid employee CSV record (employee_csv_invalid only). */
  row: number | null

  constructor(message: string, status: number, errorCode: string, row: number | null = null) {
    super(message)
    this.name = "OperatorApiError"
    this.status = status
    this.errorCode = errorCode
    this.errorDetail = message
    this.row = row
  }
}

/** Message for a failed operator request: the API detail, or a network hint. */
export function operatorErrorMessage(error: unknown): string {
  return error instanceof OperatorApiError
    ? error.errorDetail
    : "Could not reach the operator API. Check your connection and try again."
}

export function readStoredOperatorSession(): StoredOperatorSession {
  if (typeof window === "undefined") {
    return { status: "signed_out" }
  }

  let raw: string | null
  try {
    raw = window.sessionStorage.getItem(OPERATOR_SESSION_STORAGE_KEY)
  } catch {
    return { status: "invalid" }
  }
  if (raw === null) {
    return { status: "signed_out" }
  }

  let value: unknown
  try {
    value = JSON.parse(raw)
  } catch {
    clearStoredOperatorSession()
    return { status: "invalid" }
  }
  if (
    typeof value !== "object" ||
    value === null ||
    !("token" in value) ||
    !("expiresAt" in value) ||
    typeof value.token !== "string" ||
    value.token === "" ||
    typeof value.expiresAt !== "string" ||
    Number.isNaN(Date.parse(value.expiresAt))
  ) {
    clearStoredOperatorSession()
    return { status: "invalid" }
  }
  if (Date.parse(value.expiresAt) <= Date.now()) {
    clearStoredOperatorSession()
    return { status: "expired" }
  }
  return { status: "active", token: value.token, expiresAt: value.expiresAt }
}

export function storeOperatorSession(response: AuthTokenResponse): void {
  if (typeof window === "undefined") {
    return
  }
  if (
    response.access_token === "" ||
    Number.isNaN(Date.parse(response.expires_at))
  ) {
    throw new Error("Invalid operator session")
  }
  window.sessionStorage.setItem(
    OPERATOR_SESSION_STORAGE_KEY,
    JSON.stringify({ token: response.access_token, expiresAt: response.expires_at }),
  )
}

export function clearStoredOperatorSession(): void {
  if (typeof window === "undefined") {
    return
  }
  try {
    window.sessionStorage.removeItem(OPERATOR_SESSION_STORAGE_KEY)
  } catch {
    // The browser denied storage access; there is no readable persistent session.
  }
}

async function readError(response: Response): Promise<OperatorApiError> {
  let payload: { code?: unknown; detail?: unknown; row?: unknown } = {}
  try {
    payload = await response.json()
  } catch {
    // A malformed BFF response remains an explicit request failure.
  }
  const detail =
    typeof payload.detail === "string" ? payload.detail : `Operator request failed (${response.status}).`
  const code = typeof payload.code === "string" ? payload.code : "operator_request_failed"
  const row = typeof payload.row === "number" && Number.isSafeInteger(payload.row) && payload.row > 0 ? payload.row : null
  return new OperatorApiError(detail, response.status, code, row)
}

export async function mintOperatorToken(input: {
  email: string
  password: string
  expiresInSeconds?: number
}): Promise<AuthTokenResponse> {
  const response = await fetch("/api/operator/token", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      email: input.email,
      password: input.password,
      ...(input.expiresInSeconds !== undefined ? { expiresInSeconds: input.expiresInSeconds } : {}),
    }),
    cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as AuthTokenResponse
}

export async function fetchOperatorSession(token: string, signal?: AbortSignal): Promise<OperatorSession> {
  const response = await fetch("/api/operator/session", {
    headers: { Authorization: `Bearer ${token}` },
    signal, cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorSession
}

export async function fetchOperatorOrganizations(
  token: string,
  options: { offset: number; limit: number },
  signal?: AbortSignal,
): Promise<OperatorTenantFanoutResponse> {
  const params = new URLSearchParams({
    offset: String(options.offset),
    limit: String(options.limit),
  })
  const response = await fetch(`/api/operator/organizations?${params.toString()}`, {
    headers: { Authorization: `Bearer ${token}` },
    signal, cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorTenantFanoutResponse
}

export async function fetchOperatorOrganization(
  token: string,
  organizationId: string,
  signal?: AbortSignal,
): Promise<OperatorTenantRead> {
  const response = await fetch(
    `/api/operator/organizations/${encodeURIComponent(organizationId)}`,
    {
      headers: { Authorization: `Bearer ${token}` },
      signal, cache: "no-store",
    },
  )
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorTenantRead
}

export async function fetchOperatorOrganizationActivity(
  token: string,
  organizationId: string,
  signal?: AbortSignal,
): Promise<OperatorOrganizationActivityRead> {
  const response = await fetch(
    `/api/operator/organizations/${encodeURIComponent(organizationId)}/activity`,
    {
      headers: { Authorization: `Bearer ${token}` },
      signal, cache: "no-store",
    },
  )
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorOrganizationActivityRead
}

export async function fetchOperatorAssessmentRuns(
  token: string,
  organizationId: string,
  signal?: AbortSignal,
): Promise<OperatorAssessmentRunList> {
  const response = await fetch(
    `/api/operator/organizations/${encodeURIComponent(organizationId)}/assessment-runs`,
    {
      headers: { Authorization: `Bearer ${token}` },
      signal, cache: "no-store",
    },
  )
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorAssessmentRunList
}

export async function fetchOperatorSpend(
  token: string,
  days?: OperatorSpendDays,
  signal?: AbortSignal,
): Promise<OperatorSpendResponse> {
  const query = days === undefined ? "" : `?days=${days}`
  const response = await fetch(`/api/operator/spend${query}`, {
    headers: { Authorization: `Bearer ${token}` },
    signal, cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  return (await response.json()) as OperatorSpendResponse
}

export async function downloadOperatorCandidateData(
  token: string,
): Promise<{ blob: Blob; filename: string }> {
  const response = await fetch("/api/operator/candidate-data", {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  const disposition = response.headers.get("Content-Disposition") ?? ""
  const filename = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "aiw-candidate-data.zip"
  return { blob: await response.blob(), filename }
}

// ── WS23 organization management and read-only portal view ──────────────────

async function operatorRequest<T>(
  token: string,
  path: string,
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE" = "GET",
  body?: unknown,
  idempotencyKey?: string,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(path, {
    method,
    signal,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      ...(idempotencyKey === undefined ? {} : { "Idempotency-Key": idempotencyKey }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  })
  if (!response.ok) {
    throw await readError(response)
  }
  return (response.status === 204 ? undefined : await response.json()) as T
}

function organizationPath(organizationId: string, rest = ""): string {
  return `/api/operator/organizations/${encodeURIComponent(organizationId)}${rest}`
}

export function createOperatorOrganization(token: string, input: OrgCreateRequest): Promise<OrgCreateResponse> {
  return operatorRequest(token, "/api/operator/organizations", "POST", input)
}

/** Changes only the fields given; the slug and host never change. */
export function updateOperatorOrganization(token: string, organizationId: string, input: OrgUpdateRequest): Promise<OrgUpdateResponse> {
  return operatorRequest(token, organizationPath(organizationId), "PATCH", input)
}

export function fetchOperatorOrganizationEntry(token: string, organizationId: string, signal?: AbortSignal): Promise<OrgEntryConfig> {
  return operatorRequest(token, organizationPath(organizationId, "/entry"), "GET", undefined, undefined, signal)
}

/** Replaces all four entry settings; null clears one. */
export function replaceOperatorOrganizationEntry(token: string, organizationId: string, input: OrgEntryConfig): Promise<OrgEntryConfig> {
  return operatorRequest(token, organizationPath(organizationId, "/entry"), "PUT", input)
}

export function fetchOperatorOrganizationStaff(token: string, organizationId: string, signal?: AbortSignal): Promise<OrgStaffListResponse> {
  return operatorRequest(token, organizationPath(organizationId, "/staff"), "GET", undefined, undefined, signal)
}

export function addOperatorOrganizationStaff(
  token: string,
  organizationId: string,
  input: OrgStaffCreateRequest,
): Promise<OrgStaffCreateResponse> {
  return operatorRequest(token, organizationPath(organizationId, "/staff"), "POST", input)
}

export function createOperatorStaffSetupLink(
  token: string,
  organizationId: string,
  membershipId: string,
): Promise<StaffSetupLinkResponse> {
  return operatorRequest(token, organizationPath(organizationId, `/staff/${encodeURIComponent(membershipId)}/setup-link`), "POST")
}

export function disableOperatorStaff(token: string, organizationId: string, membershipId: string): Promise<void> {
  return operatorRequest(token, organizationPath(organizationId, `/staff/${encodeURIComponent(membershipId)}/disable`), "POST")
}

export function enterOperatorPortalView(token: string, organizationId: string): Promise<OperatorOrgView> {
  return operatorRequest(token, organizationPath(organizationId, "/portal-view"), "POST")
}

export function exitOperatorPortalView(token: string, organizationId: string): Promise<void> {
  return operatorRequest(token, organizationPath(organizationId, "/portal-view"), "DELETE")
}

export function fetchOperatorPortalViewStaff(token: string, organizationId: string, signal?: AbortSignal): Promise<OrgStaffListResponse> {
  return operatorRequest(token, organizationPath(organizationId, "/portal-view/staff"), "GET", undefined, undefined, signal)
}

export function fetchOperatorPortalViewDashboard(
  token: string,
  organizationId: string,
  query: { range: 7 | 30 | 90; group?: string },
  signal?: AbortSignal,
): Promise<OrgDashboardResponse> {
  // Without a group the API picks the default, as on the employer page.
  const params = new URLSearchParams({ range: String(query.range) })
  if (query.group) params.set("group", query.group)
  return operatorRequest(token, organizationPath(organizationId, `/portal-view/dashboard?${params.toString()}`), "GET", undefined, undefined, signal)
}

// Catalog and upload reads stay in the browser's operator-auth boundary.
export async function fetchOperatorScenarios(token: string, signal?: AbortSignal): Promise<import("./types").ScenarioListResponse> {
  const response = await fetch("/api/operator/scenarios", { headers: { Authorization: `Bearer ${token}` }, signal, cache: "no-store" })
  if (!response.ok) throw await readError(response)
  return response.json()
}

export async function fetchOperatorScenario(token: string, scenarioId: string, signal?: AbortSignal): Promise<import("./types").ScenarioRead> {
  const response = await fetch(`/api/operator/scenarios/${encodeURIComponent(scenarioId)}`, { headers: { Authorization: `Bearer ${token}` }, signal, cache: "no-store" })
  if (!response.ok) throw await readError(response)
  return response.json()
}

export async function fetchOperatorScenarioOptions(token: string, organizationId: string, signal?: AbortSignal): Promise<import("./types").ScenarioListResponse> {
  const response = await fetch(`/api/operator/organizations/${encodeURIComponent(organizationId)}/scenario-options`, { headers: { Authorization: `Bearer ${token}` }, signal, cache: "no-store" })
  if (!response.ok) throw await readError(response)
  return response.json()
}

export async function fetchOperatorAssignedScenarios(token: string, organizationId: string, signal?: AbortSignal): Promise<import("./types").AssignedScenarioListResponse> {
  const response = await fetch(`/api/operator/organizations/${encodeURIComponent(organizationId)}/scenarios`, { headers: { Authorization: `Bearer ${token}` }, signal, cache: "no-store" })
  if (!response.ok) throw await readError(response)
  return response.json()
}

export async function fetchOperatorEmployeeUploads(token: string, organizationId: string, signal?: AbortSignal): Promise<import("./types").EmployeeUploadListResponse> {
  const response = await fetch(`/api/operator/organizations/${encodeURIComponent(organizationId)}/employee-uploads`, { headers: { Authorization: `Bearer ${token}` }, signal, cache: "no-store" })
  if (!response.ok) throw await readError(response)
  return response.json()
}

/** Sets a library scenario's Scenario ID and availability; the first call registers it. */
export function registerOperatorScenario(
  token: string,
  scenarioId: string,
  input: ScenarioRegistrationRequest,
): Promise<ScenarioRead> {
  return operatorRequest(token, `/api/operator/scenarios/${encodeURIComponent(scenarioId)}/registration`, "PUT", input)
}

/**
 * Starts an employee preview of a library scenario. The BFF keeps the preview's
 * candidate token in httpOnly cookies and returns only the start path.
 */
export function startOperatorScenarioPreview(token: string, scenarioId: string): Promise<{ session_start_url: string }> {
  return operatorRequest(token, `/api/operator/scenarios/${encodeURIComponent(scenarioId)}/preview`, "POST")
}

/** Retires a published library scenario; existing assignments and links keep working. */
export function retireOperatorScenario(token: string, scenarioId: string): Promise<ScenarioRead> {
  return operatorRequest(token, `/api/operator/scenarios/${encodeURIComponent(scenarioId)}/retire`, "POST")
}

/**
 * Assigns a library scenario. `idempotencyKey` identifies one attempt: reuse it
 * when retrying the same attempt so the backend never copies twice.
 */
export function assignOperatorScenario(
  token: string,
  organizationId: string,
  scenarioId: string,
  arm: { conditionAssignment: ConditionAssignment; feedbackCondition: FeedbackCondition | null },
  idempotencyKey: string,
): Promise<AssignedScenario> {
  const body = {
    scenario_id: scenarioId,
    condition_assignment: arm.conditionAssignment,
    ...(arm.feedbackCondition === null ? {} : { feedback_condition: arm.feedbackCondition }),
  }
  return operatorRequest(token, organizationPath(organizationId, "/scenarios"), "POST", body, idempotencyKey)
}

export function removeOperatorScenario(token: string, organizationId: string, scenarioId: string): Promise<AssignedScenario> {
  return operatorRequest(token, organizationPath(organizationId, `/scenarios/${encodeURIComponent(scenarioId)}`), "DELETE")
}

/** Uploads employee emails for one assigned scenario; same idempotency rule as assign. */
export async function uploadOperatorEmployees(
  token: string,
  organizationId: string,
  input: { scenarioId: string; file: File },
  idempotencyKey: string,
): Promise<EmployeeUploadBatch> {
  const body = new FormData()
  body.set("scenario_id", input.scenarioId)
  body.set("file", input.file, input.file.name)
  const response = await fetch(organizationPath(organizationId, "/employee-uploads"), {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Idempotency-Key": idempotencyKey },
    body,
    cache: "no-store",
  })
  if (!response.ok) throw await readError(response)
  return response.json()
}

export async function downloadOperatorEmployeeLinks(token: string, organizationId: string, batchId: string): Promise<Blob> {
  const response = await fetch(organizationPath(organizationId, `/employee-uploads/${encodeURIComponent(batchId)}/links.csv`), {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
  })
  if (!response.ok) throw await readError(response)
  return response.blob()
}

// ── Research exports: one worker job per raw or derived zip (#472) ──────────

function researchExportPath(organizationId: string, runId: string, rest: string): string {
  return organizationPath(organizationId, `/assessment-runs/${encodeURIComponent(runId)}/research-export/${rest}`)
}

export function startOperatorResearchExport(
  token: string,
  organizationId: string,
  runId: string,
  kind: ResearchExportKind,
): Promise<ResearchExportJobStart> {
  return operatorRequest(token, researchExportPath(organizationId, runId, kind), "POST")
}

export function fetchOperatorResearchExportJob(
  token: string,
  organizationId: string,
  runId: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<ResearchExportJob> {
  return operatorRequest(
    token,
    researchExportPath(organizationId, runId, `jobs/${encodeURIComponent(jobId)}`),
    "GET",
    undefined,
    undefined,
    signal,
  )
}

/** Reads a completed job's zip; `filename` comes from Content-Disposition. */
export async function downloadOperatorResearchExport(
  token: string,
  organizationId: string,
  runId: string,
  jobId: string,
  signal?: AbortSignal,
): Promise<{ blob: Blob; filename: string | null }> {
  const response = await fetch(researchExportPath(organizationId, runId, `jobs/${encodeURIComponent(jobId)}/download`), {
    headers: { Authorization: `Bearer ${token}` },
    signal,
    cache: "no-store",
  })
  if (!response.ok) throw await readError(response)
  const disposition = response.headers.get("Content-Disposition") ?? ""
  return { blob: await response.blob(), filename: /filename="([^"]+)"/.exec(disposition)?.[1] ?? null }
}
