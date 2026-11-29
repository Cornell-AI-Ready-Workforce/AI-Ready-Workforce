import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"
import * as errorPages from "@/lib/error-page-html"
import { proxy } from "@/proxy"

beforeEach(() => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.example.edu")
  vi.stubEnv("AIW_API_BASE_URL", "https://api.test")
  vi.spyOn(console, "error").mockImplementation(() => {})
})
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); vi.restoreAllMocks() })
it("strips org assertions on platform requests", async () => {
  const response = await proxy(new NextRequest("https://app.example.edu/tryout", { headers: { host: "app.example.edu", "x-aiw-org-slug": "forged" } }))
  expect(response.headers.has("x-middleware-request-x-aiw-org-slug")).toBe(false)
})
it("hides disabled pages and direct server-action requests", async () => {
  const fetcher = vi.fn().mockImplementation((url: string) => Promise.resolve(url.includes("by-slug") ? new Response(null, { status: 204 }) : Response.json({ org_slug: "acme", portal_features: ["dashboard"] })))
  vi.stubGlobal("fetch", fetcher)
  for (const method of ["GET", "POST"]) {
    const response = await proxy(new NextRequest("https://acme.example.edu/team", { method, headers: { host: "acme.example.edu", cookie: "aiw-staff-session=stored", "next-action": "action-id" } }))
    expect(response.headers.get("x-middleware-rewrite")).toBe(`https://acme.example.edu${errorPages.NOT_FOUND_REWRITE_PATH}`)
    expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBe("acme")
  }
})
it.each([
  ["password", "https://acme.example.edu:8443/sign-in"],
  ["sso", null],
])("handles a rejected %s staff cookie with sign-in destination %s", async (mode, target) => {
  const fetcher = vi.fn().mockImplementation((url: string) => {
    if (url.includes("by-slug")) return Promise.resolve(new Response(null, { status: 204 }))
    if (url.endsWith("/v1/auth/session")) return Promise.resolve(Response.json({ detail: "Expired" }, { status: 401 }))
    return Promise.resolve(Response.json({ slug: "acme", name: "Acme", allowed_email_domain: "acme.test", staff_auth_mode: mode }))
  })
  vi.stubGlobal("fetch", fetcher)
  const response = await proxy(new NextRequest("https://acme.example.edu:8443/dashboard", { headers: { host: "acme.example.edu:8443", cookie: "aiw-staff-session=expired", "x-aiw-org-slug": "forged" } }))
  if (target) expect(response.status).toBe(307)
  else {
    expect(response.headers.get("x-middleware-rewrite")).toBe(`https://acme.example.edu:8443${errorPages.NOT_FOUND_REWRITE_PATH}`)
    expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBeNull()
    expect(response.headers.get("x-middleware-override-headers")?.split(",")).not.toContain("x-aiw-org-slug")
  }
  expect(response.headers.get("location")).toBe(target)
  expect(fetcher).toHaveBeenCalledWith("https://api.test/v1/org-portal/public?slug=acme", expect.anything())
})
it("returns an explicit error when a rejected cookie's organization lookup fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => {
    if (url.includes("by-slug")) return Promise.resolve(new Response(null, { status: 204 }))
    if (url.endsWith("/v1/auth/session")) return Promise.resolve(Response.json({ detail: "Expired" }, { status: 401 }))
    return Promise.resolve(Response.json({ detail: "secret upstream detail" }, { status: 503 }))
  }))
  const response = await proxy(new NextRequest("https://acme.example.edu/dashboard", { headers: { host: "acme.example.edu", cookie: "aiw-staff-session=expired" } }))
  expect(response.status).toBe(503)
  expect(response.headers.has("location")).toBe(false)
  expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8")
  expect(response.headers.get("cache-control")).toBe("no-store")
  expect(response.headers.get("retry-after")).toBe("60")
  expect(await response.text()).toBe(errorPages.renderStatusPage("unavailable"))
  expect(console.error).toHaveBeenCalledExactlyOnceWith("aiw_proxy_unavailable", "staff_session_failed")
})

it.each([
  ["password", "/sign-in"],
  ["sso", null],
])("serves wrong-organization HTML with the %s sign-in destination", async (mode, signInUrl) => {
  const render = vi.spyOn(errorPages, "renderStatusPage")
  const fetcher = vi.fn().mockImplementation((url: string) => {
    if (url.includes("by-slug")) return Promise.resolve(new Response(null, { status: 204 }))
    if (url.endsWith("/v1/auth/session")) return Promise.resolve(new Response("private mismatch details", { status: 403 }))
    return Promise.resolve(Response.json({ slug: "acme", staff_auth_mode: mode }))
  })
  vi.stubGlobal("fetch", fetcher)
  const response = await proxy(new NextRequest("https://acme.example.edu/dashboard", {
    headers: { host: "acme.example.edu", cookie: "aiw-staff-session=stored" },
  }))
  expect(response.status).toBe(403)
  expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8")
  expect(response.headers.get("cache-control")).toBe("no-store")
  expect(response.headers.has("retry-after")).toBe(false)
  expect(render).toHaveBeenCalledExactlyOnceWith("wrong-organization", { signInUrl })
  expect(await response.text()).toBe(errorPages.renderStatusPage("wrong-organization", { signInUrl }))
  expect(fetcher).toHaveBeenCalledWith("https://api.test/v1/org-portal/public?slug=acme", expect.anything())
})

it.each([
  ["status", "staff_session_status"],
  ["network", "staff_session_failed"],
  ["malformed-json", "staff_session_failed"],
  ["wrong-slug", "staff_session_invalid"],
  ["missing-features", "staff_session_invalid"],
])("serves unavailable HTML for a %s staff session", async (failure, cause) => {
  vi.stubGlobal("fetch", vi.fn().mockImplementation((url: string) => {
    if (url.includes("by-slug")) return Promise.resolve(new Response(null, { status: 204 }))
    if (failure === "network") return Promise.reject(new Error("private connection details"))
    if (failure === "status") return Promise.resolve(new Response("private upstream details", { status: 503 }))
    if (failure === "malformed-json") return Promise.resolve(new Response("private invalid JSON"))
    return Promise.resolve(Response.json(failure === "wrong-slug"
      ? { org_slug: "other", portal_features: ["dashboard"] }
      : { org_slug: "acme" }))
  }))
  const response = await proxy(new NextRequest("https://acme.example.edu/dashboard", {
    headers: { host: "acme.example.edu", cookie: "aiw-staff-session=private-token" },
  }))
  expect(response.status).toBe(503)
  expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8")
  expect(response.headers.get("cache-control")).toBe("no-store")
  expect(response.headers.get("retry-after")).toBe("60")
  const body = await response.text()
  expect(body).toBe(errorPages.renderStatusPage("unavailable"))
  expect(body).not.toContain("AIW_API_BASE_URL")
  expect(body).not.toContain("private")
  expect(body).not.toContain(cause)
  expect(console.error).toHaveBeenCalledExactlyOnceWith("aiw_proxy_unavailable", cause)
})
