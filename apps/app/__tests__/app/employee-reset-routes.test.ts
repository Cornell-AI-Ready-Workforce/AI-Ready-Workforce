import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { POST as admin } from "@/app/api/org-portal/employee-reset/route"
import { POST as operator } from "@/app/api/operator/organizations/[id]/employee-reset/route"

beforeEach(() => vi.stubEnv("AIW_API_BASE_URL", "https://api.test"))
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })

it.each([
  [404, "employee_task_not_found"], [409, "employee_task_started"],
  [409, "employee_task_unavailable"], [409, "employee_link_mismatch"],
] as const)("forwards both reset requests and keeps only safe refusal data for %s %s", async (status, code) => {
  const fetcher = vi.fn().mockImplementation(() => Promise.resolve(Response.json(
    { error_code: code, detail: "private@acme.example" }, { status },
  )))
  vi.stubGlobal("fetch", fetcher)
  const body = JSON.stringify({ email: "private@acme.example", dry_run: true })
  const responses = [
    await admin(new Request("https://acme.test/api/org-portal/employee-reset", {
      method: "POST", body, headers: { host: "acme.test", origin: "https://acme.test", cookie: "aiw-staff-session=stored" },
    })),
    await operator(new Request("https://localhost/api/operator/organizations/org-a/employee-reset", {
      method: "POST", body, headers: { host: "localhost", origin: "https://localhost", authorization: "Bearer operator" },
    }), { params: Promise.resolve({ id: "org-a" }) }),
  ]
  expect(fetcher.mock.calls.map(([url, init]) => [url, init.body, init.headers.get("authorization")])).toEqual([
    ["https://api.test/v1/org-portal/employee-reset", body, "Bearer stored"],
    ["https://api.test/v1/operator/organizations/org-a/employee-reset", body, "Bearer operator"],
  ])
  for (const response of responses) {
    expect(response.status).toBe(status)
    const payload = await response.json()
    expect(payload.code).toBe(code)
    expect(JSON.stringify(payload)).not.toContain("private@acme.example")
  }
})
