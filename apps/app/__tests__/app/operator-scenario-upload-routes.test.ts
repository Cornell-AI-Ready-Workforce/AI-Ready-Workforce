
import { File as NodeFile } from "node:buffer"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { GET as library } from "@/app/api/operator/scenarios/route"
import { PUT as register } from "@/app/api/operator/scenarios/[scenarioId]/registration/route"
import { POST as retire } from "@/app/api/operator/scenarios/[scenarioId]/retire/route"
import { POST as preview } from "@/app/api/operator/scenarios/[scenarioId]/preview/route"
import { DELETE as remove } from "@/app/api/operator/organizations/[id]/scenarios/[scenarioId]/route"
import { POST as assign } from "@/app/api/operator/organizations/[id]/scenarios/route"
import { GET as options } from "@/app/api/operator/organizations/[id]/scenario-options/route"
import { POST as upload } from "@/app/api/operator/organizations/[id]/employee-uploads/route"
import { GET as download } from "@/app/api/operator/organizations/[id]/employee-uploads/[batchId]/links.csv/route"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"

vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [] }) }))

const cookieNames = assessmentSessionCookieNames("sess-1")

beforeEach(() => { vi.stubEnv("AIW_API_BASE_URL", "https://api.test"); vi.stubGlobal("File", NodeFile) })
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })
const context = { params: Promise.resolve({ id: "org-a", batchId: "batch-1", scenarioId: "scenario-1" }) }
function request(method = "GET", body?: BodyInit, host = "localhost") {
  return new Request(`https://${host}/api/operator/scenarios`, { method, body,
    headers: { host, origin: `https://${host}`, authorization: "Bearer operator", "Idempotency-Key": "retry-one", "x-aiw-org-slug": "forged" } })
}
function multipart(content: string) {
  return new Request("https://localhost/api/operator/uploads", { method: "POST",
    headers: { host: "localhost", origin: "https://localhost", authorization: "Bearer operator", "Idempotency-Key": "retry", "Content-Type": "multipart/form-data; boundary=ws23" },
    body: `--ws23\r\nContent-Disposition: form-data; name="scenario_id"\r\n\r\nscenario-1\r\n--ws23\r\nContent-Disposition: form-data; name="file"; filename="staff.csv"\r\nContent-Type: text/csv\r\n\r\n${content}\r\n--ws23--\r\n` })
}

it("forwards only fixed catalog paths and retry keys using operator bearer auth", async () => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json({ items: [] })))
  vi.stubGlobal("fetch", fetcher)
  expect((await library(request())).status).toBe(200)
  expect((await options(request(), context)).status).toBe(200)
  expect((await assign(request("POST", JSON.stringify({ scenario_id: "family" })), context)).status).toBe(200)
  expect(fetcher.mock.calls[1][0]).toBe("https://api.test/v1/operator/organizations/org-a/scenario-options")
  const headers = new Headers(fetcher.mock.calls[2][1].headers)
  expect(headers.get("Idempotency-Key")).toBe("retry-one")
  expect(headers.has("x-aiw-org-slug")).toBe(false)
  expect((await library(request("GET", undefined, "acme.test"))).status).toBe(404)
})
it("bounds multipart CSV uploads and preserves the selected scenario and retry key", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ id: "batch-1" }, { status: 201 }))
  vi.stubGlobal("fetch", fetcher)
  expect((await upload(multipart("email\na@acme.example\n"), context)).status).toBe(201)
  expect(fetcher.mock.calls[0][1].body.get("scenario_id")).toBe("scenario-1")
  expect(new Headers(fetcher.mock.calls[0][1].headers).has("content-type")).toBe(false)
  for (const size of [1024 * 1024 + 1, 1024 * 1024 + 8193]) {
    const oversized = await upload(multipart("x".repeat(size)), context)
    expect(oversized.status).toBe(413)
    expect(await oversized.json()).toMatchObject({ code: "employee_csv_too_large", detail: "CSV exceeds 1 MiB." })
  }
  expect(fetcher).toHaveBeenCalledTimes(1)
})
it("returns no-store CSV downloads without accepting upstream cookies", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("email,link\r\na@acme.example,https://acme.test/l/stable\r\n",
    { headers: { "content-type": "text/csv", "set-cookie": "bad=1" } })))
  const response = await download(request(), context)
  expect(response.status).toBe(200)
  expect(response.headers.get("content-disposition")).toBe('attachment; filename="links.csv"')
  expect(response.headers.get("cache-control")).toContain("no-store")
  expect(response.headers.get("set-cookie")).toBeNull()
  expect(await response.text()).toContain("/l/stable")
})
it("preserves only the actionable missing-library error through the BFF", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ error_code: "scenario_library_unconfigured", detail: "private@example.test" }, { status: 409 }))
  vi.stubGlobal("fetch", fetcher)
  const response = await library(request())
  const payload = await response.json()
  expect(payload.code).toBe("scenario_library_unconfigured")
  expect(payload.detail).toContain("make create-scenario-library")
  expect(JSON.stringify(payload)).not.toContain("private@example.test")
  fetcher.mockResolvedValue(Response.json({ error_code: "private@example.test", detail: "secret" }, { status: 409 }))
  const unknown = await library(request())
  expect(await unknown.json()).toMatchObject({ code: "conflict", detail: "Request conflicts with current state" })
})


it.each([
  ["isolated_tenant_unsupported", 409, "This operation requires a shared-tier organization. Contact the platform operator."],
  ["scenario_draft", 409, "Publish the scenario before assigning it."],
  ["feedback_arm_requires_two_tasks", 409, "Needs a two-task scenario"],
  ["scenario_assignment_not_found", 404, "Scenario is not assigned."],
  ["assessment_run_closed", 409, "Assessment run is closed."],
  ["employee_csv_too_large", 413, "CSV exceeds 1 MiB."],
  ["employee_csv_invalid_header", 422, "CSV requires one email column."],
  ["idempotency_key_reused", 409, "Idempotency key was used with different content."],
])("passes the safe %s code to operator screens", async (code, status, detail) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: code, detail: "private@example.test" }, { status })))
  const response = status === 404
    ? await remove(request("DELETE"), context)
    : code.startsWith("employee_") || code === "assessment_run_closed"
      ? await upload(multipart("email\na@acme.example\n"), context)
      : await assign(request("POST", JSON.stringify({ scenario_id: "family" })), context)
  expect(response.status).toBe(status)
  expect(await response.json()).toMatchObject({ code, detail })
})

it.each([1, 1.5, 0, "private@example.test"])(
  "forwards only a positive integer CSV row (%s) and no upstream email",
  async (row) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      error_code: "employee_csv_invalid", row, detail: "private@example.test", email: "private@example.test",
    }, { status: 422 })))
    const response = await upload(multipart("email\nbad\n"), context)
    expect(response.status).toBe(422)
    expect(await response.json()).toEqual({
      code: "employee_csv_invalid", detail: "CSV must be UTF-8 with valid email rows.", request_id: expect.any(String),
      ...([1, 10000].includes(row as number) ? { row } : {}),
    })
  },
)

it("forwards a registration to its fixed path and keeps the slug conflict code", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ id: "scenario-1", registered: true }))
  vi.stubGlobal("fetch", fetcher)
  const body = JSON.stringify({ slug: "vendor-review", availability: "all", organization_id: null })
  expect((await register(request("PUT", body), context)).status).toBe(200)
  const [url, init] = fetcher.mock.calls[0]
  expect(url).toBe("https://api.test/v1/operator/scenarios/scenario-1/registration")
  expect(init.method).toBe("PUT")
  expect(JSON.parse(init.body)).toEqual(JSON.parse(body))
  expect(new Headers(init.headers).get("Authorization")).toBe("Bearer operator")
  fetcher.mockResolvedValue(Response.json({ error_code: "scenario_slug_taken", detail: "private@example.test" }, { status: 409 }))
  expect(await (await register(request("PUT", body), context)).json()).toMatchObject({
    code: "scenario_slug_taken", detail: "Scenario slug already registered.",
  })
})

it("keeps the preview's candidate token in httpOnly cookies and returns only the start path", async () => {
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
  const launch = {
    session_id: "sess-1", candidate_id: "assessment_preview_1", organization_id: "org_library", participant_id: "part-1",
    run_id: null, is_preview: true, session_start_url: "/session/sess-1/start", session_bootstrap: {},
    access_token: "candidate-jwt", token_type: "bearer", expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    kid: "v1", organization_slug: "scenario-library",
  }
  const fetcher = vi.fn().mockResolvedValue(Response.json(launch, { status: 201 }))
  vi.stubGlobal("fetch", fetcher)
  const response = await preview(request("POST"), context)
  expect(fetcher.mock.calls[0][0]).toBe("https://api.test/v1/operator/scenario-library/task-families/scenario-1/preview-session")
  expect(response.status).toBe(200)
  const body = await response.text()
  expect(JSON.parse(body)).toEqual({ session_start_url: "/session/sess-1/start" })
  expect(body).not.toContain("candidate-jwt")
  const cookies = response.headers.getSetCookie()
  expect(cookies.find((cookie) => cookie.startsWith(`${cookieNames.token}=candidate-jwt`))).toMatch(/HttpOnly/i)
  expect(cookies.some((cookie) => cookie.startsWith(`${cookieNames.sessionId}=sess-1`))).toBe(true)
  expect(cookies.some((cookie) => cookie.startsWith(`${cookieNames.orgSlug}=scenario-library`))).toBe(true)

  fetcher.mockResolvedValue(Response.json({ ...launch, session_start_url: "https://evil.example/session/sess-1/start" }, { status: 201 }))
  const redirected = await preview(request("POST"), context)
  expect(redirected.status).toBe(502)
  expect(redirected.headers.getSetCookie()).toEqual([])
})

it("forwards Retire to the library wrapper and keeps its refusal codes", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ id: "scenario-1", status: "retired" }))
  vi.stubGlobal("fetch", fetcher)
  expect((await retire(request("POST"), context)).status).toBe(200)
  expect(fetcher.mock.calls[0][0]).toBe("https://api.test/v1/operator/scenario-library/task-families/scenario-1/retire")
  fetcher.mockResolvedValue(Response.json({ error_code: "scenario_not_published", detail: "private@example.test" }, { status: 409 }))
  expect(await (await retire(request("POST"), context)).json()).toMatchObject({
    code: "scenario_not_published", detail: "Only a published scenario can be retired.",
  })
  fetcher.mockResolvedValue(Response.json({ error_code: "scenario_retired", detail: "private@example.test" }, { status: 409 }))
  expect(await (await assign(request("POST", JSON.stringify({ scenario_id: "family" })), context)).json()).toMatchObject({
    code: "scenario_retired", detail: "Scenario is retired.",
  })
})

it("maps an assignment of a family on a retired scorer (L541)", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
    Response.json({ error_code: "scoring_protocol_retired", detail: "scoring_protocol_retired:moves_v1" }, { status: 409 })))
  const response = await assign(request("POST", JSON.stringify({ scenario_id: "family" })), context)
  expect(response.status).toBe(409)
  expect(await response.json()).toMatchObject({ code: "scoring_protocol_retired", detail: "This scenario uses a retired scorer." })
})

it("keeps the code of an assignment or a preview of a family without a scoring unit", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation(() => Promise.resolve(
    Response.json({ error_code: "scoring_unit_required", detail: "scoring_unit_required" }, { status: 409 }))))
  for (const response of [await assign(request("POST", JSON.stringify({ scenario_id: "family" })), context), await preview(request("POST"), context)]) {
    expect(response.status).toBe(409)
    expect((await response.json()).code).toBe("scoring_unit_required")
  }
})
