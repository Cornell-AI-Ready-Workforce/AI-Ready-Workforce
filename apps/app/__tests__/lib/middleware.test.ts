import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"

import { NOT_FOUND_REWRITE_PATH, renderStatusPage } from "@/lib/error-page-html"
import { TRYOUT_VISITOR_COOKIE, TRYOUT_VISITOR_HEADER } from "@/lib/aiw/tryout-visitor"
import { proxy } from "@/proxy"

function makeRequest(url: string): NextRequest {
  return new NextRequest(url)
}

function expectNotFound(response: Response, url: string, orgSlug: string | null = null) {
  expect(response.headers.get("x-middleware-rewrite")).toBe(new URL(NOT_FOUND_REWRITE_PATH, url).toString())
  expect(response.headers.get("location")).toBeNull()
  expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBe(orgSlug)
  expect(response.headers.get("x-middleware-request-x-aiw-pathname")).toBe(new URL(url).pathname)
  expect(response.headers.has("x-aiw-org-slug")).toBe(false)
}

beforeEach(() => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "")
  vi.stubEnv("AIW_API_BASE_URL", "http://api.test")
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204 })))
  vi.spyOn(console, "error").mockImplementation(() => {})
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("proxy org routing", () => {
  it("binds a fresh tryout view to the browser's scoped visitor cookie", async () => {
    const response = await proxy(new NextRequest("https://localhost/tryout", {
      headers: { [TRYOUT_VISITOR_HEADER]: "ignored" },
    }))
    const visitor = response.cookies.get(TRYOUT_VISITOR_COOKIE)
    expect(visitor).toMatchObject({ httpOnly: true, path: "/tryout", sameSite: "lax", maxAge: 2592000 })
    expect(visitor?.value).toMatch(/^[0-9a-f-]{36}$/)
    expect(response.headers.get(`x-middleware-request-${TRYOUT_VISITOR_HEADER}`)).toBe(visitor?.value)
    expect(response.headers.get(TRYOUT_VISITOR_HEADER)).toBeNull()
    expect(fetch).not.toHaveBeenCalled()
  })
  it("starts the staff check before the tenant lookup resolves without adding success calls", async () => {
    const deadlines = vi.spyOn(AbortSignal, "timeout")
    const tenant = Promise.withResolvers<Response>()
    const fetcher = vi.fn((url: string) => url.includes("/tenant/") ? tenant.promise : Promise.resolve(Response.json({
      org_slug: "acme", portal_features: ["dashboard"],
    })))
    vi.stubGlobal("fetch", fetcher)
    const pending = proxy(new NextRequest("https://acme.test/dashboard", {
      headers: { cookie: "aiw-staff-session=staff-token" },
    }))
    try {
      expect(fetcher).toHaveBeenCalledTimes(2)
      expect(fetcher.mock.calls[1][0]).toBe("http://api.test/v1/auth/session")
    } finally {
      tenant.resolve(new Response(null, { status: 204 }))
    }
    expect((await pending).status).toBe(200)
    expect(fetcher).toHaveBeenCalledTimes(2)
    expect(deadlines.mock.calls).toEqual([[5000], [5000]])
    expect(vi.mocked(fetch).mock.calls[1][1]?.signal?.aborted).toBe(false)
  })

  it.each([404, 503, "network"] as const)("keeps tenant %s precedence and cancels the unused staff body", async (status) => {
    const tenant = Promise.withResolvers<Response>()
    const staff = Promise.withResolvers<Response>()
    const cancel = vi.fn()
    const fetcher = vi.fn((url: string) => url.includes("/tenant/") ? tenant.promise : staff.promise)
    vi.stubGlobal("fetch", fetcher)
    const url = "https://acme.test/dashboard"
    const pending = proxy(new NextRequest(url, { headers: { cookie: "aiw-staff-session=staff-token" } }))
    if (status === "network") tenant.reject(new Error("private tenant failure"))
    else tenant.resolve(new Response(null, { status }))
    const response = await pending
    if (status === 404) expectNotFound(response, url)
    else {
      expect(response.status).toBe(503)
      expect(console.error).toHaveBeenCalledWith("aiw_proxy_unavailable", status === "network" ? "org_lookup_failed" : "org_lookup_status")
    }
    try {
      expect(vi.mocked(fetch).mock.calls[1][1]?.signal?.aborted).toBe(true)
    } finally {
      staff.resolve(new Response(new ReadableStream({ cancel }), { status: 401 }))
    }
    await vi.waitFor(() => expect(cancel).toHaveBeenCalledOnce())
    expect(fetcher).toHaveBeenCalledTimes(2)
  })

  it("discards an early staff transport error when the tenant is missing", async () => {
    const tenant = Promise.withResolvers<Response>()
    vi.stubGlobal("fetch", vi.fn((url: string) => url.includes("/tenant/") ? tenant.promise : Promise.reject(new Error("staff failed"))))
    const url = "https://acme.test/dashboard"
    const pending = proxy(new NextRequest(url, { headers: { cookie: "aiw-staff-session=staff-token" } }))
    await Promise.resolve()
    tenant.resolve(new Response(null, { status: 404 }))
    expectNotFound(await pending, url)
    expect(console.error).not.toHaveBeenCalled()
  })

  it("does not check a staff cookie on an organization candidate path", async () => {
    const response = await proxy(new NextRequest("https://acme.test/session/x/feedback", {
      headers: { cookie: "aiw-staff-session=staff-token" },
    }))
    expect(response.status).toBe(200)
    expect(fetch).toHaveBeenCalledExactlyOnceWith("http://api.test/v1/tenant/by-slug/acme", expect.anything())
  })

  it("returns 404 for an invalid slug without calling the directory", async () => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 422 }))
    const response = await proxy(makeRequest("https://foo_bar.ai-ready-workforce.ai.cornell.edu/dashboard"))
    expectNotFound(response, "https://foo_bar.ai-ready-workforce.ai.cornell.edu/dashboard")
    expect(fetch).not.toHaveBeenCalled()
  })

  it.each(["/", "/dashboard", "/tryout"])("rejects an unknown org at %s before routing", async (pathname) => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
    vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 404 }))
    const url = `https://missing.ai-ready-workforce.ai.cornell.edu${pathname}`
    const response = await proxy(new NextRequest(url, { headers: { "x-aiw-org-slug": "forged" } }))
    expectNotFound(response, url)
  })

  it.each(["acme.ai-ready-workforce.ai.cornell.edu", "acme.app.ai-ready-workforce.ai.cornell.edu"])(
    "routes a registered org at %s using the directory lookup", async (host) => {
      vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
      const response = await proxy(makeRequest(`https://${host}/dashboard`))
      expect(response.status).toBe(200)
      expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBe("acme")
      expect(fetch).toHaveBeenCalledWith("http://api.test/v1/tenant/by-slug/acme", expect.objectContaining({
        cache: "no-store",
        signal: expect.any(AbortSignal),
      }))
    },
  )

  it.each([
    [503, "org_lookup_status"],
    ["network", "org_lookup_failed"],
    ["configuration", "org_lookup_unconfigured"],
  ] as const)("serves unavailable HTML on org lookup failure: %s", async (failure, cause) => {
    if (failure === "network") vi.mocked(fetch).mockRejectedValue(new Error("private connection details"))
    else if (failure === "configuration") vi.stubEnv("AIW_API_BASE_URL", undefined)
    else vi.mocked(fetch).mockResolvedValue(new Response(null, { status: failure }))
    const response = await proxy(makeRequest("http://acme.localhost:3000/dashboard"))
    expect(response.status).toBe(503)
    expect(response.headers.get("location")).toBeNull()
    expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8")
    expect(response.headers.get("cache-control")).toBe("no-store")
    expect(response.headers.get("retry-after")).toBe("60")
    const body = await response.text()
    expect(body).toBe(renderStatusPage("unavailable"))
    expect(body).not.toContain("AIW_API_BASE_URL")
    expect(body).not.toContain("private connection details")
    expect(body).not.toContain(cause)
    expect(console.error).toHaveBeenCalledExactlyOnceWith("aiw_proxy_unavailable", cause)
    if (failure === "configuration") expect(fetch).not.toHaveBeenCalled()
  })

  it.each(["/", "/?participantId=p&assignmentId=a&projectId=j", "/session/session_123/launch", "/operator"])(
    "preserves the production platform route %s without an org lookup", async (path) => {
      vi.stubEnv("NODE_ENV", "production")
      vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
      const response = await proxy(makeRequest(`https://app.ai-ready-workforce.ai.cornell.edu${path}`))
      expect(response.status).toBe(200)
      expect(response.headers.get("x-middleware-next")).toBe("1")
      expect(response.headers.get("location")).toBeNull()
      expect(fetch).not.toHaveBeenCalled()
    },
  )

  it.each([
    ["development", "/tryout/unavailable"],
    ["production", "/tryout"],
  ])("serves %s platform open entry at %s", async (mode, pathname) => {
    vi.stubEnv("NODE_ENV", mode)
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "aiw.test")
    const response = await proxy(makeRequest(`https://aiw.test${pathname}`))
    expect(response.status).toBe(200)
    expect(response.headers.get("location")).toBeNull()
    expect(response.headers.get("x-middleware-next")).toBe("1")
  })

  it("does not reclassify an unknown host from an external domain lookup", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          organization_id: "tenant_a",
          slug: "acme",
          display_name: "Acme",
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    )
    vi.stubGlobal("fetch", fetchMock)

    const response = await proxy(
      new NextRequest("http://assessment.partner.com/dashboard", { headers: { "x-aiw-org-slug": "forged" } }),
    )

    expectNotFound(response, "http://assessment.partner.com/dashboard")
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("allows the ALB health probe from a private-IP host", async () => {
    vi.stubEnv("NODE_ENV", "production")

    const response = await proxy(
      new NextRequest("http://10.0.12.34:3000/health", {
        headers: { host: "10.0.12.34:3000" },
      }),
    )

    expect(response.status).toBe(200)
    expect(response.headers.get("location")).toBeNull()
  })

  it("keeps non-health paths on a private-IP host rejected", async () => {
    vi.stubEnv("NODE_ENV", "production")

    const response = await proxy(
      new NextRequest("http://10.0.12.34:3000/health/details", {
        headers: { host: "10.0.12.34:3000" },
      }),
    )

    expectNotFound(response, "http://10.0.12.34:3000/health/details")
  })

  it("redirects the development platform root to the operator portal", async () => {
    const response = await proxy(makeRequest("http://localhost:3000/"))

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe("http://localhost:3000/operator")
  })

  it("serves the front door in dev when a Connect arrival carries participantId", async () => {
    const response = await proxy(
      makeRequest(
        "http://localhost:3000/?participantId=p-1&assignmentId=a-1&projectId=j-1",
      ),
    )

    expect(response.status).toBe(200)
    expect(response.headers.get("x-middleware-next")).toBe("1")
  })

  it("returns 404 for the dev tree in production", async () => {
    vi.stubEnv("NODE_ENV", "production")

    const response = await proxy(makeRequest("https://localhost/dev/design-system"))

    expectNotFound(response, "https://localhost/dev/design-system")
  })

  it.each(["/?participantId=p&assignmentId=a&projectId=j", "/?participantId=", "/tryout"])(
    "forwards the org slug to public entry at %s", async (path) => {
      const response = await proxy(makeRequest(`http://acme.localhost:3000${path}`))
      expect(response.headers.get("x-middleware-next")).toBe("1")
      expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBe("acme")
      expect(response.headers.get("location")).toBeNull()
    },
  )

  it("redirects the organization root to the org dashboard", async () => {
    const response = await proxy(
      makeRequest("http://acme.localhost:3000/"),
    )

    expect(response.status).toBe(307)
    expect(response.headers.get("location")).toBe(
      "http://acme.localhost:3000/dashboard",
    )
  })

  it("returns 404 for employer pages on the platform host", async () => {
    const response = await proxy(makeRequest("http://localhost:3000/dashboard?tab=recent"))
    expectNotFound(response, "http://localhost:3000/dashboard?tab=recent")
  })

  it("allows public assessment launch links on the platform host", async () => {
    const response = await proxy(
      makeRequest("http://localhost:3000/assessment/start?token=test-token"),
    )

    expect(response.status).toBe(200)
    expect(response.headers.get("location")).toBeNull()
  })

  it("allows candidate assessment feedback pages on the platform host", async () => {
    const response = await proxy(
      makeRequest("http://localhost:3000/session/session_123/feedback"),
    )

    expect(response.status).toBe(200)
    expect(response.headers.get("location")).toBeNull()
  })

  it.each(["/dev", "/dev/complete-login"])("returns 404 for %s on organization hosts", async (path) => {
    const response = await proxy(makeRequest(`http://acme.localhost:3000${path}`))
    expectNotFound(response, `http://acme.localhost:3000${path}`, "acme")
  })


})
