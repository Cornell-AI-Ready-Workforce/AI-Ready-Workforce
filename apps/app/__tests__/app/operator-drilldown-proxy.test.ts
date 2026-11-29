import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { GET as getOperatorOrganization } from "@/app/api/operator/organizations/[id]/route"
import { GET as getOperatorOrganizations } from "@/app/api/operator/organizations/route"
import { GET as getOperatorOrganizationActivity } from "@/app/api/operator/organizations/[id]/activity/route"
import { GET as getOperatorAssessmentRuns } from "@/app/api/operator/organizations/[id]/assessment-runs/route"
import { POST as postOperatorResearchExport } from "@/app/api/operator/organizations/[id]/assessment-runs/[runId]/research-export/[kind]/route"

import { GET as getOperatorResearchExportJob } from "@/app/api/operator/organizations/[id]/assessment-runs/[runId]/research-export/jobs/[jobId]/route"
import { GET as downloadOperatorResearchExport } from "@/app/api/operator/organizations/[id]/assessment-runs/[runId]/research-export/jobs/[jobId]/download/route"

const RUN_ID = "11111111-2222-4333-8444-555555555555"
const JOB_ID = "417b0da4-3ed5-4190-9e35-ef4af68d7514"
const jobContext = (jobId = JOB_ID) => ({ params: Promise.resolve({ id: "tenant-a", runId: RUN_ID, jobId }) })
const BASE = "https://api.aiw.example.test"
const DETAIL = {
  assigned_scenario_count: 1,
  assigned_scenarios: [{
    id: "assignment-1", scenario_id: "scenario-1", scenario_slug: "generator-smoke", scenario_name: "Smoke",
    task_family_id: "family-copy", source_version: 1, mode: "pinned", run_id: "run-1", task_count: 2,
    total_minutes: 30, links_issued: 3, assigned_by: "operator", assigned_at: "2026-09-30T00:00:00Z", removed_at: null,
    condition_assignment: "fixed", feedback_condition: "ai_feedback",
  }],
  allowed_email_domain: "tenant-a.test",
  created_at: "2026-09-30T00:00:00Z",
  organization_status: "suspended",
  staff_count: 2,
  entered_count: null,
  completed_count: null,
  last_activity_at: null,
  portal_activity_error: { code: "employee_population_unconfigured", detail: "Employee dashboard population is not configured." },
  organization_id: "tenant-a",
  slug: "tenant-a",
  name: "Tenant A",
  kind: "customer",
  isolation_tier: "shared",
  status: "available",
  health: { status: "ok", latency_ms: 12, detail: {} },
  usage: { window_days: 30, sessions: 4, emails_sent: 3, reports_available: 2 },
  error: null,
}
const ACTIVITY = {
  organization_id: "tenant-a",
  status: "available",
  activity: {
    active_cases: 3,
    awaiting_review: 2,
    in_flight_jobs: 1,
    scored_session_count: 4,
    recent_sessions: [
      {
        id: "11111111-2222-4333-8444-555555555555",
        status: "submitted",
        review_status: "awaiting_review",
        last_scored_at: null,
        created_at: "2026-08-12T00:00:00Z",
        score_status: "scoring_protocol_retired",
        candidate_label: "must be dropped",
      },
    ],
  },
  error: null,
}

const context = (id = "tenant-a") => ({ params: Promise.resolve({ id }) })
const exportContext = (
  id = "tenant-a",
  runId = "11111111-2222-4333-8444-555555555555",
  kind = "raw",
) => ({ params: Promise.resolve({ id, runId, kind }) })
const request = (authorization = "Bearer op-jwt") =>
  new Request("https://app.test/api/operator/organizations/tenant-a", {
    headers: authorization ? { Authorization: authorization } : {},
  })
const formRequest = (token = "op-jwt") =>
  new Request("https://app.test/api/operator/organizations/tenant-a/research-export/raw", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(token ? { token } : {}),
  })

describe("operator drill-down BFF", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", BASE)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it("preserves scenario counts and validated assignments in the organization list", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      items: [{ ...DETAIL, assigned_scenarios: [{ ...DETAIL.assigned_scenarios[0], private_field: "drop" }] }],
      total: 1, offset: 0, limit: 50,
    })))
    const response = await getOperatorOrganizations(request())
    expect(response.status).toBe(200)
    expect((await response.json()).items).toEqual([DETAIL])
  })

  it.each([
    { assigned_scenario_count: -1 },
    { assigned_scenario_count: "1" },
    { assigned_scenarios: {} },
    { assigned_scenarios: [{ ...DETAIL.assigned_scenarios[0], mode: "unknown" }] },
    { assigned_scenarios: [{ ...DETAIL.assigned_scenarios[0], links_issued: 1.5 }] },
    { assigned_scenarios: [{ ...DETAIL.assigned_scenarios[0], assigned_at: "invalid" }] },
    { assigned_scenarios: [{ ...DETAIL.assigned_scenarios[0], feedback_condition: "no_feedback" }] },
    { organization_status: "deleted" },
  ])("rejects malformed portal metadata %j", async (invalid) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ ...DETAIL, ...invalid })))
    const response = await getOperatorOrganization(request(), context())
    expect(response.status).toBe(502)
  })

  it("forwards fixed detail and activity reads with no-store responses", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ ...DETAIL, ignored: "drop" }))
      .mockResolvedValueOnce(Response.json({ ...ACTIVITY, ignored: "drop" }))
    vi.stubGlobal("fetch", apiFetch)

    const detail = await getOperatorOrganization(request(), context())
    const activity = await getOperatorOrganizationActivity(request(), context())

    expect(detail.status).toBe(200)
    await expect(detail.json()).resolves.toEqual(DETAIL)
    expect(detail.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    expect(activity.status).toBe(200)
    const activityBody = await activity.json()
    expect(activityBody).toEqual({
      ...ACTIVITY,
      activity: {
        ...ACTIVITY.activity,
        recent_sessions: [
          {
            id: "11111111-2222-4333-8444-555555555555",
            status: "submitted",
            review_status: "awaiting_review",
            last_scored_at: null,
            created_at: "2026-08-12T00:00:00Z",
            score_status: "scoring_protocol_retired",
          },
        ],
      },
    })
    expect(JSON.stringify(activityBody)).not.toContain("candidate_label")
    expect(apiFetch.mock.calls[0][0]).toBe(`${BASE}/v1/operator/organizations/tenant-a`)
    expect(apiFetch.mock.calls[1][0]).toBe(
      `${BASE}/v1/operator/organizations/tenant-a/activity`,
    )
    expect(apiFetch.mock.calls[0][1].headers.Authorization).toBe("Bearer op-jwt")
    expect(apiFetch.mock.calls[0][1].cache).toBe("no-store")
    expect(apiFetch.mock.calls[0][1].redirect).toBe("error")
  })

  it.each([getOperatorOrganization, getOperatorOrganizationActivity])(
    "rejects missing auth before reading backend configuration",
    async (handler) => {
      vi.stubEnv("AIW_API_BASE_URL", "")
      const apiFetch = vi.fn()
      vi.stubGlobal("fetch", apiFetch)

      const response = await handler(request(""), context())

      expect(response.status).toBe(401)
      await expect(response.json()).resolves.toEqual({
        code: "operator_sign_in_required",
        detail: "Operator sign-in required.",
      })
      expect(apiFetch).not.toHaveBeenCalled()
    },
  )

  it.each([getOperatorOrganization, getOperatorOrganizationActivity])(
    "maps unknown organizations to one sanitized allowlisted error",
    async (handler) => {
      const apiFetch = vi.fn().mockResolvedValue(
        Response.json(
          { detail: "organization_missing:tenant-secret", stack: "secret" },
          { status: 404 },
        ),
      )
      vi.stubGlobal("fetch", apiFetch)

      const response = await handler(request(), context("tenant-secret"))
      const responseBody = await response.text()

      expect(response.status).toBe(404)
      expect(JSON.parse(responseBody)).toEqual({
        code: "operator_organization_not_found",
        detail: "Organization not found.",
      })
      expect(responseBody).not.toContain("tenant-secret")
    },
  )

  it("accepts an encoded registry id without narrowing its database contract", async () => {
    const apiFetch = vi.fn().mockResolvedValue(Response.json(DETAIL))
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorOrganization(request(), context("tenant.a:pilot"))

    expect(response.status).toBe(200)
    expect(apiFetch.mock.calls[0][0]).toBe(
      `${BASE}/v1/operator/organizations/tenant.a%3Apilot`,
    )
  })

  const [recentSession] = ACTIVITY.activity.recent_sessions
  it.each([
    { active_cases: -1 },
    { recent_sessions: [{ ...recentSession, score_status: "retired" }] },
    { recent_sessions: [{ ...recentSession, score_status: undefined }] },
  ])("rejects an invalid successful activity response %j", async (invalid) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json({
          ...ACTIVITY,
          activity: { ...ACTIVITY.activity, ...invalid },
        }),
      ),
    )

    const response = await getOperatorOrganizationActivity(request(), context())

    expect(response.status).toBe(502)
    await expect(response.json()).resolves.toEqual({
      code: "operator_upstream_invalid_response",
      detail: "Operator API returned an invalid response.",
    })
  })

  it("forwards the independent assessment-run list for a dedicated tenant", async () => {
    const apiFetch = vi.fn().mockResolvedValue(
      Response.json({
        items: [
          {
            id: "11111111-2222-4333-8444-555555555555",
            organization_id: "tenant-a",
            task_family_id: "3dbdd93f-3cbb-43f6-8fd2-38a6e7dc1fe2",
            attempt_keys: [],
            policy: {
              oral_defense_required: false,
              condition_assignment: "randomized",
              feedback_condition: "ai_feedback",
            },
            title: "Internal QA run",
            status: "closed",
            panel_study: false,
            created_by: null,
            created_at: "2026-08-29T00:00:00Z",
            updated_at: "2026-08-29T01:00:00Z",
          },
        ],
      }),
    )
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorAssessmentRuns(request(), context())

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual({
      items: [
        {
          id: "11111111-2222-4333-8444-555555555555",
          title: "Internal QA run",
          status: "closed",
          created_at: "2026-08-29T00:00:00Z",
          updated_at: "2026-08-29T01:00:00Z",
        },
      ],
    })
    expect(apiFetch.mock.calls[0][0]).toBe(
      `${BASE}/v1/operator/organizations/tenant-a/assessment-runs`,
    )
  })

  it.each(["raw", "derived"])("enqueues a %s export with the operator bearer", async (kind) => {
    const job = { job_id: "417b0da4-3ed5-4190-9e35-ef4af68d7514", kind, status: "pending" }
    const apiFetch = vi.fn().mockResolvedValue(Response.json(job, { status: 202 }))
    vi.stubGlobal("fetch", apiFetch)
    const response = await postOperatorResearchExport(request(), exportContext("tenant-a", undefined, kind))
    expect(response.status).toBe(202)
    expect(await response.json()).toEqual(job)
    expect(apiFetch.mock.calls[0][0]).toBe(
      `${BASE}/v1/operator/organizations/tenant-a/assessment-runs/11111111-2222-4333-8444-555555555555/research-export/${kind}`,
    )
    expect(apiFetch.mock.calls[0][1]).toMatchObject({
      method: "POST", headers: { Authorization: "Bearer op-jwt" }, cache: "no-store", redirect: "error",
    })
  })

  it("rejects a form token without an Authorization header", async () => {
    const job = { job_id: "417b0da4-3ed5-4190-9e35-ef4af68d7514", kind: "raw", status: "pending" }
    const apiFetch = vi.fn().mockResolvedValue(Response.json(job, { status: 202 }))
    vi.stubGlobal("fetch", apiFetch)
    const response = await postOperatorResearchExport(formRequest(), exportContext())
    expect(response.status).toBe(401)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("rejects an export without a token before calling the API", async () => {
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    const response = await postOperatorResearchExport(request(""), exportContext())
    expect(response.status).toBe(401)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it.each(["pending", "completed", "failed_permanent"])("proxies %s job status and drops private fields", async (status) => {
    const job = {
      job_id: JOB_ID, kind: "derived", status,
      error_code: status === "failed_permanent" ? "policy_blocked" : null,
      filename: status === "completed" ? `assessment-run-${RUN_ID}-research-derived.zip` : null,
    }
    const apiFetch = vi.fn().mockResolvedValue(Response.json({ ...job, private_field: "secret" }))
    vi.stubGlobal("fetch", apiFetch)
    const response = await getOperatorResearchExportJob(request(), jobContext())
    expect(response.status).toBe(200)
    expect(await response.json()).toEqual(job)
    expect(response.headers.get("Cache-Control")).toContain("no-store")
    expect(apiFetch.mock.calls[0][0]).toBe(`${BASE}/v1/operator/organizations/tenant-a/assessment-runs/${RUN_ID}/research-export/jobs/${JOB_ID}`)
    expect(apiFetch.mock.calls[0][1]).toMatchObject({ method: "GET", headers: { Authorization: "Bearer op-jwt" } })
  })

  it.each([getOperatorResearchExportJob, downloadOperatorResearchExport])("checks download and status credentials and job IDs", async (handler) => {
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    expect((await handler(request(""), jobContext())).status).toBe(401)
    expect((await handler(request(), jobContext("../private"))).status).toBe(400)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("rejects malformed job status", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ job_id: JOB_ID, kind: "raw", status: "secret", filename: null, error_code: null })))
    expect((await getOperatorResearchExportJob(request(), jobContext())).status).toBe(502)
  })

  it.each(["derived"])("streams %s download before upstream completion and cancels on disconnect", async (kind) => {
    const chunk = new Uint8Array([0x50, 0x4b, 0x03, 0x04])
    const cancel = vi.fn()
    let source!: ReadableStreamDefaultController<Uint8Array>
    const upstream = new Response(new ReadableStream<Uint8Array>({
      start(controller) { source = controller }, cancel,
    }), {
      headers: {
        "Content-Type": "application/zip", "X-Export-Sha256": "a".repeat(64),
        "Content-Disposition": `attachment; filename="assessment-run-${RUN_ID}-research-${kind}.zip"`,
      },
    })
    const arrayBuffer = vi.spyOn(upstream, "arrayBuffer")
    const apiFetch = vi.fn().mockResolvedValue(upstream)
    vi.stubGlobal("fetch", apiFetch)
    const response = await downloadOperatorResearchExport(request(), jobContext())
    expect(response.status).toBe(200)
    expect(response.headers.get("Content-Disposition")).toBe(upstream.headers.get("Content-Disposition"))
    expect(response.headers.get("X-Export-Sha256")).toBe("a".repeat(64))
    expect(apiFetch.mock.calls[0][0]).toBe(`${BASE}/v1/operator/organizations/tenant-a/assessment-runs/${RUN_ID}/research-export/jobs/${JOB_ID}/download`)
    expect(arrayBuffer).not.toHaveBeenCalled()
    source.enqueue(chunk)
    const reader = response.body!.getReader()
    expect(await reader.read()).toEqual({ value: chunk, done: false })
    await reader.cancel()
    expect(cancel).toHaveBeenCalledOnce()
  })

  it.each([
    [409, "research_export_not_ready"],
    [410, "research_export_expired"],
    [503, "research_export_storage_unavailable"],
    [404, "operator_research_export_not_found"],
  ])("preserves export error %s without exposing upstream details", async (status, code) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: code, detail: "private candidate text" }, { status: Number(status) })))
    const response = await downloadOperatorResearchExport(request(), jobContext())
    expect(response.status).toBe(status)
    const body = await response.json()
    expect(body.code).toBe(code)
    expect(body.detail).not.toContain("private candidate")
  })

  it("preserves the storage-unavailable submission error", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: "research_export_storage_unavailable", detail: "private" }, { status: 503 })))
    const response = await postOperatorResearchExport(request(), exportContext())
    expect(response.status).toBe(503)
    expect((await response.json()).code).toBe("research_export_storage_unavailable")
  })

  it("rejects and closes a download with an unexpected filename", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    const cancel = vi.fn()
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(new ReadableStream({ cancel }), { headers: {
      "Content-Type": "application/zip", "X-Export-Sha256": "a".repeat(64),
      "Content-Disposition": 'attachment; filename="private.zip"',
    } })))
    expect((await downloadOperatorResearchExport(request(), jobContext())).status).toBe(502)
    expect(cancel).toHaveBeenCalledOnce()
  })

  it.each([
    ["json", "invalid successful response"],
    ["fetch", "TypeError: network error"],
    ["status", "upstream status 503"],
  ])("keeps private export data out of %s failure logs", async (failure, detail) => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined)
    const apiFetch = vi.fn()
    if (failure === "json") apiFetch.mockResolvedValue(new Response("PRIVATE"))
    else if (failure === "status") apiFetch.mockResolvedValue(new Response("PRIVATE", { status: 503 }))
    else apiFetch.mockRejectedValue(new TypeError("PRIVATE"))
    vi.stubGlobal("fetch", apiFetch)
    const response = await getOperatorResearchExportJob(request(), jobContext())
    expect(response.status).toBe(failure === "status" ? 503 : 502)
    expect(log).toHaveBeenCalledWith("Operator proxy failure", expect.objectContaining({ detail }))
    expect(JSON.stringify(log.mock.calls)).not.toContain("PRIVATE")
    expect(await response.text()).not.toContain("PRIVATE")
  })
})
