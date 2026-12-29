import "server-only"

import { NextResponse } from "next/server"
import { resolveAiwHost } from "@/lib/org-host"
import { setAssessmentSessionCookies } from "@/lib/aiw/assessment-session-cookie-writer"
import { forwardedClientIp } from "@/lib/aiw/client-ip"
import { applyClearedStaffSessionCookies, applyStaffSessionCookies, STAFF_SESSION_COOKIE } from "@/lib/staff-session"

const PRIVATE = { "Cache-Control": "private, no-store, max-age=0" }
const ERRORS: Record<number, [string, string]> = {
  400: ["bad_request", "Invalid request"], 401: ["unauthorized", "Sign in required"],
  403: ["forbidden", "Request not allowed"], 404: ["not_found", "Not Found"],
  405: ["read_only", "Operator portal view is read only"], 409: ["conflict", "Request conflicts with current state"],
  410: ["expired", "Setup link is no longer valid"], 413: ["too_large", "Request too large"],
  422: ["validation_error", "Request validation failed"], 429: ["rate_limited", "Rate limit exceeded"],
  502: ["upstream_invalid", "Portal API returned an invalid response"], 503: ["unavailable", "Portal API is unavailable"],
}
// A code keeps its own detail only on the listed status(es).
const CODED_ERRORS = new Map<string, { status: number | readonly number[]; detail: string }>([
  // Staff sign-in and setup refuse with 403; employee-link starts refuse with 409.
  ["organization_suspended", { status: [403, 409], detail: "Organization is suspended" }],
  ["organization_archived", { status: [403, 409], detail: "Organization is archived" }],
  ["isolated_tenant_unsupported", { status: 409, detail: "This operation requires a shared-tier organization. Contact the platform operator." }],
  ["email_domain_mismatch", { status: 422, detail: "Email must use the organization's allowed domain" }],
  ["staff_exists", { status: 409, detail: "Staff membership already exists" }],
  ["user_inactive", { status: 409, detail: "User is inactive" }],
  ["cannot_disable_self", { status: 409, detail: "Cannot disable your own membership" }],
  ["last_org_admin", { status: 409, detail: "Cannot disable the last active org admin" }],
  ["scenario_library_unconfigured", { status: 409, detail: "Scenario library is not configured. Run make create-scenario-library first." }],
  ["scenario_draft", { status: 409, detail: "Publish the scenario before assigning it." }],
  ["scenario_already_assigned", { status: 409, detail: "Scenario is already assigned." }],
  ["scenario_unavailable", { status: 409, detail: "Scenario is unavailable to this organization." }],
  ["scenario_publication_invalid", { status: 409, detail: "Scenario publication checks failed." }],
  ["scenario_slug_taken", { status: 409, detail: "Scenario slug already registered." }],
  ["scenario_retired", { status: 409, detail: "Scenario is retired." }],
  ["scenario_not_published", { status: 409, detail: "Only a published scenario can be retired." }],
  ["scenario_arm_changed", { status: 409, detail: "Scenario was assigned with a different arm." }],
  ["feedback_arm_requires_two_tasks", { status: 409, detail: "Needs a two-task scenario" }],
  ["scoring_protocol_retired", { status: 409, detail: "This scenario uses a retired scorer." }],
  ["scoring_unit_required", { status: 409, detail: "This scenario has no scoring unit. Push its bundle with a scoring/ folder." }],
  ["scenario_not_assigned", { status: 409, detail: "Assign the scenario before uploading employees." }],
  ["scenario_assignment_not_found", { status: 404, detail: "Scenario is not assigned." }],
  ["assessment_run_closed", { status: 409, detail: "Assessment run is closed." }],
  ["employee_task_not_found", { status: 404, detail: ERRORS[404][1] }],
  ["employee_task_started", { status: 409, detail: ERRORS[409][1] }],
  ["employee_task_unavailable", { status: 409, detail: ERRORS[409][1] }],
  ["employee_link_mismatch", { status: 409, detail: ERRORS[409][1] }],
  ["employee_csv_too_large", { status: 413, detail: "CSV exceeds 1 MiB." }],
  ["employee_csv_too_many_rows", { status: 413, detail: "CSV exceeds 10,000 rows." }],
  ["employee_csv_invalid_header", { status: 422, detail: "CSV requires one email column." }],
  ["employee_csv_no_rows", { status: 422, detail: "CSV has no email rows." }],
  ["employee_csv_invalid", { status: 422, detail: "CSV must be UTF-8 with valid email rows." }],
  ["employee_csv_invalid_file_name", { status: 422, detail: "CSV file name is invalid." }],
  ["employee_domain_unconfigured", { status: 409, detail: "Configure the organization's employee domain." }],
  ["idempotency_key_reused", { status: 409, detail: "Idempotency key was used with different content." }],
])

export function portalError(status: number, requestId = crypto.randomUUID(), errorCode?: string, row?: unknown): NextResponse {
  const coded = CODED_ERRORS.get(errorCode ?? "")
  const [code, detail] = coded && [coded.status].flat().includes(status)
    ? [errorCode, coded.detail]
    : ERRORS[status] ?? ERRORS[503]
  const rowDetail = code === "employee_csv_invalid" && typeof row === "number" && Number.isSafeInteger(row) && row > 0 ? { row } : {}
  return NextResponse.json({ code, detail, request_id: requestId, ...rowDetail }, { status, headers: { ...PRIVATE, "X-Request-Id": requestId } })
}

export function sameOrigin(request: Request): boolean {
  const protocol = process.env.NODE_ENV === "production" ? "https:" : new URL(request.url).protocol
  const host = request.headers.get("host") ?? new URL(request.url).host
  return request.headers.get("origin") === `${protocol}//${host}`
}

async function boundedBody(request: Request, limit: number, tooLargeCode?: string): Promise<Uint8Array<ArrayBuffer> | Response> {
  const reader = request.body?.getReader()
  if (!reader) return new Uint8Array(0)
  let size = 0
  const chunks: Uint8Array[] = []
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      size += value.byteLength
      if (size > limit) { await reader.cancel(); return portalError(413, undefined, tooLargeCode) }
      chunks.push(value)
    }
    const bytes = new Uint8Array(size)
    let offset = 0
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length }
    return bytes
  } catch { return portalError(400) }
  finally { reader.releaseLock() }
}

type PortalForwardOptions = { operator?: boolean; publicAuth?: boolean; establishSession?: boolean; assessmentLaunch?: boolean; multipart?: boolean; csv?: boolean; idempotent?: boolean }

// Internal helper only. Route files supply fixed paths; no browser-selected URL.
export async function forwardPortal(request: Request, path: string, options: PortalForwardOptions = {}): Promise<Response> {
  const requestId = crypto.randomUUID()
  const host = resolveAiwHost(request.headers.get("host") ?? new URL(request.url).host)
  if (host.kind !== (options.operator ? "platform" : "organization")) return portalError(404, requestId)
  if (!["GET", "HEAD"].includes(request.method) && !sameOrigin(request)) return portalError(403, requestId)
  const headers = new Headers({ "X-Request-Id": requestId, "Content-Type": "application/json" })
  if (!options.operator) headers.set("x-aiw-org-slug", host.orgSlug!)
  if (options.operator) {
    const authorization = request.headers.get("authorization")
    if (!authorization?.match(/^Bearer \S+$/i)) return portalError(401, requestId)
    headers.set("Authorization", authorization)
  } else if (!options.publicAuth) {
    const token = request.headers.get("cookie")?.split(";")
      .map((cookie) => cookie.trim())
      .find((cookie) => cookie.startsWith(`${STAFF_SESSION_COOKIE}=`))
      ?.slice(STAFF_SESSION_COOKIE.length + 1)
    if (!token) return portalError(401, requestId)
    headers.set("Authorization", `Bearer ${token}`)
  }
  if (options.publicAuth) {
    const ip = forwardedClientIp(request.headers)
    if (ip) headers.set("X-Forwarded-For", ip)
  }
  if (options.idempotent) {
    const key = request.headers.get("Idempotency-Key")
    if (!key || key.length > 128) return portalError(422, requestId)
    headers.set("Idempotency-Key", key)
  }
  let body: string | FormData | undefined
  if (request.method === "POST" || request.method === "PUT" || request.method === "PATCH") {
    const bytes = await boundedBody(request, options.multipart ? 1024 * 1024 + 8192 : 8192, options.multipart ? "employee_csv_too_large" : undefined)
    if (bytes instanceof Response) return bytes
    try {
      if (options.multipart) {
        const parsed = await new Response(bytes, { headers: { "Content-Type": request.headers.get("content-type") ?? "" } }).formData()
        const file = parsed.get("file")
        if ([...parsed.keys()].some(key => !["file", "scenario_id"].includes(key)) || parsed.getAll("file").length !== 1 || parsed.getAll("scenario_id").length !== 1 || typeof parsed.get("scenario_id") !== "string" || (file === null || typeof file === "string")) return portalError(422, requestId)
        if (file.size > 1024 * 1024) return portalError(413, requestId, "employee_csv_too_large")
        headers.delete("Content-Type")
        body = parsed
      } else {
        body = JSON.stringify(JSON.parse(new TextDecoder().decode(bytes) || "{}"))
      }
    } catch { return portalError(400, requestId) }
  }
  const base = process.env.AIW_API_BASE_URL?.trim().replace(/\/$/, "")
  if (!base) return portalError(503, requestId)
  let upstream: Response
  try {
    upstream = await fetch(`${base}${path}`, { method: request.method, headers, body, cache: "no-store", redirect: "error", signal: AbortSignal.timeout(options.multipart ? 120000 : 10000) })
  } catch { return portalError(503, requestId) }
  if (!upstream.ok) {
    let errorCode: string | undefined
    let row: unknown
    if ([403, 404, 409, 413, 422].includes(upstream.status)) {
      try {
        const error = await upstream.json()
        errorCode = error?.error_code
        row = error?.row
      } catch { /* Invalid error bodies use the generic status error. */ }
    } else {
      await upstream.body?.cancel()
    }
    const response = portalError(ERRORS[upstream.status] ? upstream.status : 503, requestId, errorCode, row)
    const retry = upstream.headers.get("retry-after")
    if (upstream.status === 429 && retry && /^\d{1,6}$/.test(retry)) response.headers.set("Retry-After", retry)
    return response
  }
  if (upstream.status === 204) return new NextResponse(null, { status: 204, headers: PRIVATE })
  if (options.csv) {
    if (!upstream.headers.get("content-type")?.startsWith("text/csv")) { await upstream.body?.cancel(); return portalError(502, requestId) }
    return new Response(upstream.body, { headers: { ...PRIVATE, "Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="links.csv"' } })
  }
  let payload
  try { payload = await upstream.json() } catch { return portalError(502, requestId) }
  if (options.establishSession) {
    const expiresAt = Date.parse(payload?.expires_at)
    const session = payload?.session
    if (typeof payload?.access_token !== "string" || !Number.isFinite(expiresAt) || expiresAt <= Date.now() || !session || session.org_slug !== host.orgSlug) return portalError(502, requestId)
    const { user_id, email, display_name, organization_id, org_slug, organization_name, role, session_mode, portal_features, permissions } = session
    const response = NextResponse.json({ user_id, email, display_name, organization_id, org_slug, organization_name, role, session_mode, portal_features, permissions }, { headers: { ...PRIVATE, "X-Request-Id": requestId } })
    return applyStaffSessionCookies(response, { accessToken: payload.access_token, orgSlug: host.orgSlug!, expiresAt: payload.expires_at })
  }
  if (options.assessmentLaunch) {
    // The candidate token goes only into httpOnly cookies; the browser receives the start path.
    const target = `/session/${payload?.session_id}/start`
    if (typeof payload?.access_token !== "string" || typeof payload?.session_id !== "string" || payload.session_start_url !== target) return portalError(502, requestId)
    const response = NextResponse.json({ session_start_url: target }, { headers: { ...PRIVATE, "X-Request-Id": requestId } })
    try { await setAssessmentSessionCookies(response.cookies, payload) } catch { return portalError(502, requestId) }
    return response
  }
  return NextResponse.json(payload, { status: upstream.status, headers: { ...PRIVATE, "X-Request-Id": requestId } })
}

export function signOutStaff(request: Request): Response {
  if (resolveAiwHost(request.headers.get("host") ?? new URL(request.url).host).kind !== "organization") return portalError(404)
  if (!sameOrigin(request)) return portalError(403)
  return applyClearedStaffSessionCookies(new NextResponse(null, { status: 204, headers: PRIVATE }))
}

export function portalDashboardQuery(request: Request): string | null {
  const query = new URL(request.url).searchParams
  if ([...query.keys()].some((key) => !["range", "group"].includes(key)) || query.getAll("range").length > 1 || query.getAll("group").length > 1) return null
  const range = query.get("range") ?? "30"
  const group = query.get("group")
  if (!["7", "30", "90"].includes(range) || (group !== null && group !== "all" && !/^scn:[0-9a-f-]{36}$/i.test(group))) return null
  return new URLSearchParams({ range, ...(group !== null ? { group } : {}) }).toString()
}
