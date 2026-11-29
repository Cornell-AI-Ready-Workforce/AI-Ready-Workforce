import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import * as React from "react"
import { NextRequest } from "next/server"

// Use React's real server cache implementation; its default client export is a no-op.
vi.mock("react", async () => {
  const { createRequire } = await import("node:module")
  const { dirname, join } = await import("node:path")
  const require = createRequire(import.meta.url)
  return require(join(dirname(require.resolve("react/package.json")), "react.react-server.js"))
})

const { request } = vi.hoisted(() => ({ request: { slug: "acme", token: "staff-acme", path: "/dashboard" } }))
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ host: `${request.slug}.test`, "x-aiw-pathname": request.path }),
  cookies: async () => ({ get: (name: string) => name === "aiw-staff-session" ? { value: request.token } : undefined }),
}))

import { proxy } from "@/proxy"
import { usesOrgPortal } from "@/lib/org-portal-mode"
import { getCurrentStaffSession } from "@/lib/staff-session"
import { loadOrgPortalDashboard, loadOrgPortalSession, loadOrgPortalStaff, loadOrgPublic } from "@/lib/aiw/org-portal-loaders"

type CacheDispatcher = { getCacheForType: <T>(factory: () => T) => T }
const internals = (React as unknown as {
  __SERVER_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE: { A: CacheDispatcher | null }
}).__SERVER_INTERNALS_DO_NOT_USE_OR_WARN_USERS_THEY_CANNOT_UPGRADE

async function renderRequest<T>(read: () => Promise<T>): Promise<T> {
  const previous = internals.A
  const cache = new Map<() => unknown, unknown>()
  // Simulate the renderer's per-request cache dispatcher, not cache() itself.
  internals.A = {
    getCacheForType<T>(factory: () => T): T {
      if (!cache.has(factory)) cache.set(factory, factory())
      return cache.get(factory) as T
    },
  }
  try {
    return await read()
  } finally {
    internals.A = previous
  }
}

const apiFetch = vi.fn(async (url: string) => {
  const { pathname } = new URL(url)
  if (pathname.startsWith("/v1/tenant/by-slug/")) return new Response(null, { status: 204 })
  if (pathname === "/v1/auth/session") return Response.json({
    org_slug: request.slug, role: "org_admin", portal_features: ["dashboard", "team"],
  })
  if (pathname === "/v1/org-portal/public") return Response.json({ slug: request.slug, staff_auth_mode: "password" })
  if (pathname === "/v1/org-portal/dashboard" || pathname === "/v1/org-portal/staff") return Response.json({ items: [] })
  throw new Error(`Unexpected backend path: ${pathname}`)
})

beforeEach(() => {
  request.slug = "acme"
  request.token = "staff-acme"
  apiFetch.mockClear()
  vi.stubEnv("AIW_API_BASE_URL", "https://api.test")
  vi.stubGlobal("fetch", apiFetch)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe("organization portal request cache", () => {
  it.each(["dashboard", "team"] as const)("makes five backend fetches for one /%s request", async (page) => {
    request.path = `/${page}`
    const response = await proxy(new NextRequest(`https://${request.slug}.test/${page}`, {
      headers: { host: `${request.slug}.test`, cookie: `aiw-staff-session=${request.token}` },
    }))
    expect(response.status).toBe(200)
    expect(apiFetch).toHaveBeenCalledTimes(2)

    await renderRequest(async () => {
      // Employer layout, then OrgDashboardRoute/OrgTeamRoute loader calls.
      expect(await usesOrgPortal()).toBe(true)
      await loadOrgPortalSession(page)
      if (page === "dashboard") await loadOrgPortalDashboard()
      else await Promise.all([loadOrgPortalStaff(), loadOrgPublic()])
    })

    expect(apiFetch).toHaveBeenCalledTimes(5)
    expect(apiFetch.mock.calls.filter(([url]) => url.includes("/auth/session"))).toHaveLength(2)
    expect(apiFetch.mock.calls.filter(([url]) => url.includes("/org-portal/public"))).toHaveLength(1)
  })

  it("shares in-flight reads within a render and isolates the next organization's request", async () => {
    for (const slug of ["acme", "other"]) {
      request.slug = slug
      request.token = `staff-${slug}`
      const [session, , org] = await renderRequest(() => Promise.all([
        getCurrentStaffSession(), getCurrentStaffSession(), loadOrgPublic(), loadOrgPublic(),
      ]))
      expect(session?.org_slug).toBe(slug)
      expect(org.slug).toBe(slug)
    }
    expect(apiFetch).toHaveBeenCalledTimes(4)
  })

  it.each(["dashboard", "team"] as const)("starts /%s data while the single render session read is pending", async (page) => {
    request.path = `/${page}`
    const session = Promise.withResolvers<Response>()
    const started = Promise.withResolvers<void>()
    const fetcher = vi.fn((url: string) => {
      if (url.endsWith("/auth/session")) return session.promise
      started.resolve()
      return Promise.resolve(Response.json({ items: [] }))
    })
    vi.stubGlobal("fetch", fetcher)
    const pending = renderRequest<unknown>(() => page === "dashboard" ? loadOrgPortalDashboard() : loadOrgPortalStaff())
    await started.promise
    try {
      expect(fetcher).toHaveBeenCalledTimes(2)
      expect(fetcher.mock.calls.filter(([url]) => url.includes("/auth/session"))).toHaveLength(1)
    } finally {
      session.resolve(Response.json({ org_slug: request.slug, role: "org_admin", portal_features: [page] }))
    }
    await expect(pending).resolves.toEqual({ items: [] })
    expect(fetcher).toHaveBeenCalledTimes(2)
  })
})
