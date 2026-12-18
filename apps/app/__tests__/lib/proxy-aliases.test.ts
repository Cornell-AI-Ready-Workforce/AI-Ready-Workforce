import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { NextRequest } from "next/server"

import { NOT_FOUND_REWRITE_PATH } from "@/lib/error-page-html"
import { proxy } from "@/proxy"

beforeEach(() => {
  vi.stubEnv("NODE_ENV", "production")
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.example.edu")
  vi.stubEnv("AIW_API_BASE_URL", "")
  vi.stubGlobal("fetch", vi.fn())
  vi.spyOn(console, "error").mockImplementation(() => {})
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

it.each([
  ["ops.app.example.edu", "https://app.example.edu/operator"],
  ["operator.app.example.edu", "https://app.example.edu/operator"],
  ["ops.example.edu", "https://app.example.edu/operator"],
  ["operator.example.edu", "https://app.example.edu/operator"],
  ["www.app.example.edu", "https://app.example.edu/dev/design-system?tab=recent&filter=a%2Fb"],
  ["www.example.edu", "https://app.example.edu/dev/design-system?tab=recent&filter=a%2Fb"],
  ["example.edu", "https://app.example.edu/dev/design-system?tab=recent&filter=a%2Fb"],
  ["ops.app.example.edu.", "https://app.example.edu/operator"],
])(
  "redirects alias %s with exact HTTPS 308 Location before routing or lookup", async (host, target) => {
    const response = await proxy(new NextRequest("http://internal.test/dev/design-system?tab=recent&filter=a%2Fb", {
      headers: { host: `${host.toUpperCase()}:8443`, "x-forwarded-proto": "http" },
    }))
    expect(response.status).toBe(308)
    expect(response.headers.get("location")).toBe(target)
    expect(fetch).not.toHaveBeenCalled()
  },
)

it.each(["invalid host", "app.example.edu:invalid-port", "[invalid-ipv6]"])(
  "logs a fixed code and preserves platform routing with invalid configuration: %s", async (appDomain) => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", appDomain)
    const response = await proxy(new NextRequest("http://localhost:3000/tryout"))
    expect(response.headers.get("x-middleware-rewrite")).toBe("http://localhost:3000/tryout/library")
    expect(response.headers.get("location")).toBeNull()
    expect(console.error).toHaveBeenCalledExactlyOnceWith("aiw_proxy_invalid_AIW_APP_BASE_DOMAIN")
    expect(fetch).not.toHaveBeenCalled()
  },
)

it("logs invalid cached configuration on every request and refreshes when the raw value changes", async () => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "invalid host")
  for (let i = 0; i < 2; i++) await proxy(new NextRequest("http://localhost:3000/tryout"))
  expect(console.error).toHaveBeenCalledTimes(2)
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.other.edu")
  const response = await proxy(new NextRequest("https://www.other.edu/team?range=7"))
  expect(response.headers.get("location")).toBe("https://app.other.edu/team?range=7")
})

it("does not retain redirect path or search changes in the cached configuration", async () => {
  for (const [host, path, target] of [
    ["www.example.edu", "/dashboard?range=7", "/dashboard?range=7"],
    ["ops.example.edu", "/team?range=90", "/operator"],
    ["www.example.edu", "/tryout", "/tryout"],
  ]) {
    const response = await proxy(new NextRequest(`https://${host}${path}`))
    expect(response.headers.get("location")).toBe(`https://app.example.edu${target}`)
  }
})

it("preserves local organization lookup when alias configuration is invalid", async () => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", "invalid host")
  vi.stubEnv("AIW_API_BASE_URL", "https://api.test")
  vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 204 }))
  const response = await proxy(new NextRequest("http://acme.localhost:3000/dashboard"))
  expect(response.headers.get("x-middleware-next")).toBe("1")
  expect(response.headers.get("x-middleware-request-x-aiw-org-slug")).toBe("acme")
  expect(fetch).toHaveBeenCalledWith("https://api.test/v1/tenant/by-slug/acme", expect.anything())
  expect(console.error).toHaveBeenCalledExactlyOnceWith("aiw_proxy_invalid_AIW_APP_BASE_DOMAIN")
})

it.each(["ops.localhost", "operator.test", "www.test"])(
  "does not redirect local alias %s without a configured platform host", async (host) => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "")
    const url = `http://${host}:3000/tryout`
    const response = await proxy(new NextRequest(url))
    expect(response.headers.get("location")).toBeNull()
    expect(response.headers.get("x-middleware-rewrite")).toBe(new URL(NOT_FOUND_REWRITE_PATH, url).toString())
    expect(fetch).not.toHaveBeenCalled()
  },
)

it.each(["app.example.edu", "aiw.test"])("keeps canonical platform host %s without a self redirect", async (host) => {
  vi.stubEnv("AIW_APP_BASE_DOMAIN", host)
  const response = await proxy(new NextRequest(`https://${host}/tryout`))
  expect(response.headers.get("x-middleware-rewrite")).toBe(`https://${host}/tryout/library`)
  expect(response.headers.get("location")).toBeNull()
  expect(fetch).not.toHaveBeenCalled()
})

it.each(["www.example.edu.attacker.test", "nested.ops.example.edu", "notops.example.edu.attacker.test"])(
  "does not redirect a hostname containing alias text: %s", async (host) => {
    const response = await proxy(new NextRequest(`https://${host}/tryout`))
    expect(response.headers.get("location")).toBeNull()
    expect(response.headers.get("x-middleware-rewrite")).toBe(`https://${host}${NOT_FOUND_REWRITE_PATH}`)
    expect(fetch).not.toHaveBeenCalled()
  },
)
