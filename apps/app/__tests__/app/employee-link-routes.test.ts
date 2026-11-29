import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { POST } from "@/app/l/[token]/start/route"

vi.mock("next/headers", () => ({ cookies: async () => ({ getAll: () => [] }) }))

const cookieNames = assessmentSessionCookieNames("session-1")

const context = { params: Promise.resolve({ token: "stable-link-token" }) }
const request = (host = "acme.test", origin = "https://acme.test") => new Request(`https://${host}/l/stable-link-token/start`, {
  method: "POST", headers: { host, origin, "x-aiw-org-slug": "forged" },
})

beforeEach(() => {
  vi.stubEnv("AIW_API_BASE_URL", "https://api.test")
  vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
})
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals() })

it("asserts the real org host and sets host-only assessment cookies after launch", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({
    session_id: "session-1", candidate_id: "candidate-1", organization_id: "org-1", organization_slug: "acme",
    session_start_url: "/session/session-1/launch", access_token: "candidate-token",
    expires_at: new Date(Date.now() + 3600000).toISOString(),
  }))
  vi.stubGlobal("fetch", fetcher)
  const response = await POST(request(), context)
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toBe("/session/session-1/launch")
  expect(response.headers.get("cache-control")).toContain("no-store")
  expect(response.headers.get("set-cookie")).toContain(`${cookieNames.token}=candidate-token`)
  expect(response.headers.get("set-cookie")).not.toMatch(/Domain=/i)
  expect(await response.text()).not.toContain("candidate-token")
  expect(fetcher.mock.calls[0][0]).toBe("https://api.test/v1/assessment-launch")
  expect(new Headers(fetcher.mock.calls[0][1].headers).get("x-aiw-org-slug")).toBe("acme")
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ token: "stable-link-token" })
})

it("rejects platform-host and sibling-origin starts before contacting the API", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher)
  expect((await POST(request("app.test", "https://app.test"), context)).status).toBe(404)
  expect((await POST(request("acme.test", "https://other.test"), context)).status).toBe(403)
  expect(fetcher).not.toHaveBeenCalled()
})

it.each([404, 409, 410])("uses the invalid-link state for API status %s without exposing its body", async (status) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ detail: "secret@example.test" }, { status })))
  const response = await POST(request(), context)
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toMatch(/^\/link-unavailable\?/)
  expect(response.headers.get("set-cookie")).toBeNull()
  expect(await response.text()).not.toContain("secret")
})

it.each(["organization_suspended", "organization_archived"])("shows the cannot-start state for a %s launch refusal", async (errorCode) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error_code: errorCode, detail: "x" }, { status: 409 })))
  const response = await POST(request(), context)
  expect(response.status).toBe(303)
  expect(response.headers.get("location")).toBe("/link-unavailable?reason=not_ready")
  expect(response.headers.get("set-cookie")).toBeNull()
})

it.each(["https://evil.test/session/session-1/launch", "//evil.test/", "/session/other/launch"])("refuses unsafe session redirect %s", async (target) => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
    session_id: "session-1", organization_slug: "acme", access_token: "secret", session_start_url: target,
    expires_at: new Date(Date.now() + 3600000).toISOString(),
  })))
  const response = await POST(request(), context)
  expect(response.status).toBe(502)
  expect(response.headers.get("set-cookie")).toBeNull()
})

const { inspectPage, publicOrg, redirect } = vi.hoisted(() => ({
  inspectPage: vi.fn(),
  publicOrg: vi.fn(),
  redirect: vi.fn((url: string) => { throw new Error(`redirect ${url}`) }),
}))
vi.mock("@/lib/aiw/org-portal-loaders", () => ({ loadEmployeeLinkContext: inspectPage, loadOrgPublic: publicOrg }))
vi.mock("next/navigation", () => ({ redirect }))
import EmployeeLinkPage from "@/app/l/[token]/page"
import { renderToStaticMarkup } from "react-dom/server"
import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"
import { AiwApiError } from "@/lib/aiw/types"

it("renders a read-only branded Start form and the approved invalid state", async () => {
  inspectPage.mockResolvedValue({ organization: { name: "Acme" } })
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher)
  const html = renderToStaticMarkup(await EmployeeLinkPage(context))
  expect(html).toContain('method="post"')
  expect(html).toContain('action="/l/stable-link-token/start"')
  expect(html).toContain("Acme")
  expect(html).toContain(">ACM</span>")
  expect(fetcher).not.toHaveBeenCalled()
  inspectPage.mockRejectedValue(new AiwApiError("invalid", { status: 404, errorCode: "not_found", errorDetail: "invalid" }))
  publicOrg.mockResolvedValue({ name: "Acme" })
  const invalid = renderToStaticMarkup(await EmployeeLinkPage(context))
  expect(invalid).toContain("This link is not valid")
  expect(invalid).toContain("Ask your Acme contact for a new link.")
  expect(invalid).toContain('role="alert"')
  expect(invalid).not.toContain("<form")
})

it.each(["organization_suspended", "organization_archived"])("shows the cannot-start state for a %s refusal of the link, as the Start route does", async (errorCode) => {
  inspectPage.mockRejectedValue(new AiwApiError("refused", { status: 409, errorCode, errorDetail: "x" }))
  await expect(EmployeeLinkPage(context)).rejects.toThrow("redirect /link-unavailable?reason=not_ready")
  expect(redirect).toHaveBeenCalledWith("/link-unavailable?reason=not_ready")
})

it("keeps the invalid-link state for an unrelated 409", async () => {
  redirect.mockClear()
  inspectPage.mockRejectedValue(new AiwApiError("closed", { status: 409, errorCode: "assessment_run_closed", errorDetail: "closed" }))
  publicOrg.mockResolvedValue({ name: "Acme" })
  const html = renderToStaticMarkup(await EmployeeLinkPage(context))
  expect(html).toContain("This link is not valid")
  expect(redirect).not.toHaveBeenCalled()
})
