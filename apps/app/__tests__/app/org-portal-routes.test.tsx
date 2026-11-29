import type { ReactElement } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

// The real loaders and session helpers run; only the request, cookies and API
// client are faked, so the redirect and 404 come from the production path.
const { api, cookie } = vi.hoisted(() => ({
  api: {
    getCurrentStaffSession: vi.fn(),
    getOrgPortalDashboard: vi.fn(),
    getOrgPortalStaff: vi.fn(),
    getOrgPublic: vi.fn(),
  },
  cookie: { token: "staff-token" as string | null },
}))
vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }))
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ host: "acme.localhost:3000" }),
  cookies: async () => ({
    get: (name: string) => (name === "aiw-staff-session" && cookie.token ? { value: cookie.token } : undefined),
  }),
}))
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND")
  },
  redirect: (url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`)
  },
}))
vi.mock("@/lib/aiw/client", () => ({ createAiwClientFromEnv: () => api }))

import {
  OrgPortalDashboard,
  OrgPortalDashboardUnavailable,
  OrgPortalShell,
  OrgPortalTeam,
} from "@/components/portal/org-portal"
import { OrgDashboardRoute, OrgTeamRoute } from "@/components/portal/org-portal-routes"
import { AiwApiError } from "@/lib/aiw/types"

const SESSION = {
  email: "dana.whitfield@acme.example",
  organization_name: "Acme",
  org_slug: "acme",
  role: "org_admin",
  portal_features: ["dashboard", "team"],
}
const DTO = { window: { range_days: 30 }, group: "all" }

const dashboard = (params: Record<string, string> = {}) =>
  OrgDashboardRoute({ searchParams: Promise.resolve(params) }) as Promise<ReactElement<{ children: ReactElement }>>

function apiError(status: number) {
  return new AiwApiError(`error: ${status}`, { status, errorCode: "error", errorDetail: "detail" })
}

beforeEach(() => {
  vi.clearAllMocks()
  cookie.token = "staff-token"
  api.getCurrentStaffSession.mockResolvedValue(SESSION)
  api.getOrgPortalDashboard.mockResolvedValue(DTO)
  api.getOrgPublic.mockResolvedValue({ name: "Acme", allowed_email_domain: "acme.example", staff_auth_mode: "password" })
  api.getOrgPortalStaff.mockResolvedValue({ items: [] })
})

describe("org-host dashboard", () => {
  it("passes the session and DTO to the shell and dashboard, with range and group from the URL", async () => {
    const page = await dashboard({ range: "7", group: "Warehouse leads" })

    expect(page.type).toBe(OrgPortalShell)
    expect(page.props).toMatchObject({ orgName: "Acme", email: "dana.whitfield@acme.example", role: "org_admin", page: "dashboard" })
    expect(page.props.children.type).toBe(OrgPortalDashboard)
    expect(page.props.children.props).toEqual({ dto: DTO })
    expect(api.getOrgPortalDashboard).toHaveBeenCalledWith("staff-token", "acme", 7, "Warehouse leads")
  })

  it("falls back to 30 days for an invalid range and leaves a missing group to the API default", async () => {
    await dashboard({ range: "365" })
    expect(api.getOrgPortalDashboard).toHaveBeenCalledWith("staff-token", "acme", 30, undefined)
  })

  it("renders the explicit unavailable state for a 503, never a dashboard", async () => {
    api.getOrgPortalDashboard.mockRejectedValue(apiError(503))

    const page = await dashboard()

    expect(page.props.children.type).toBe(OrgPortalDashboardUnavailable)
    expect(page.props.children.props).toEqual({ status: 503 })
  })

  it("404s an unknown group", async () => {
    api.getOrgPortalDashboard.mockRejectedValue(apiError(404))
    await expect(dashboard({ group: "nope" })).rejects.toThrow("NEXT_NOT_FOUND")
  })

  it("sends a signed-out visitor to /sign-in", async () => {
    cookie.token = null
    await expect(dashboard()).rejects.toThrow("NEXT_REDIRECT /sign-in")
    expect(api.getOrgPortalDashboard).not.toHaveBeenCalled()
  })

  it("404s when the dashboard feature is off", async () => {
    api.getCurrentStaffSession.mockResolvedValue({ ...SESSION, portal_features: ["team"] })
    api.getOrgPortalDashboard.mockRejectedValue(apiError(403))
    await expect(dashboard()).rejects.toThrow("NEXT_NOT_FOUND")
    expect(api.getOrgPortalDashboard).toHaveBeenCalledOnce()
  })
})

describe("org-host team", () => {
  it("lets an org admin manage staff with the org's email domain", async () => {
    const page = (await OrgTeamRoute()) as ReactElement<{ children: ReactElement }>

    expect(page.props).toMatchObject({ page: "team", role: "org_admin" })
    expect(page.props.children.type).toBe(OrgPortalTeam)
    expect(page.props.children.props).toEqual({
      members: [],
      emailDomain: "acme.example",
      canManage: true,
      selfEmail: "dana.whitfield@acme.example",
    })
  })

  it("shows staff members the team read only", async () => {
    api.getCurrentStaffSession.mockResolvedValue({ ...SESSION, role: "org_staff" })

    const page = (await OrgTeamRoute()) as ReactElement<{ children: ReactElement }>

    expect(page.props.children.props).toMatchObject({ canManage: false })
  })

  it("sends a signed-out visitor to /sign-in", async () => {
    cookie.token = null
    await expect(OrgTeamRoute()).rejects.toThrow("NEXT_REDIRECT /sign-in")
    expect(api.getOrgPortalStaff).not.toHaveBeenCalled()
  })

  it("404s when the team feature is off", async () => {
    api.getCurrentStaffSession.mockResolvedValue({ ...SESSION, portal_features: ["dashboard"] })
    api.getOrgPortalStaff.mockRejectedValue(apiError(403))
    await expect(OrgTeamRoute()).rejects.toThrow("NEXT_NOT_FOUND")
    expect(api.getOrgPortalStaff).toHaveBeenCalledOnce()
  })
})

it.each(["dashboard", "team"])("starts %s data before the session resolves", async (page) => {
  const session = Promise.withResolvers<typeof SESSION>()
  const started = Promise.withResolvers<void>()
  api.getCurrentStaffSession.mockReturnValue(session.promise)
  const read = page === "dashboard" ? api.getOrgPortalDashboard : api.getOrgPortalStaff
  read.mockImplementation(() => { started.resolve(); return Promise.resolve(page === "dashboard" ? DTO : { items: [] }) })
  const pending = page === "dashboard" ? dashboard() : OrgTeamRoute()
  await started.promise
  try {
    expect(api.getCurrentStaffSession).toHaveBeenCalled()
    expect(read).toHaveBeenCalledOnce()
  } finally {
    session.resolve(SESSION)
  }
  await pending
})

it.each(["dashboard", "team"])("preserves the %s sign-in redirect after an early data failure", async (page) => {
  api.getCurrentStaffSession.mockRejectedValue(apiError(401))
  api.getOrgPortalDashboard.mockRejectedValue(apiError(500))
  api.getOrgPortalStaff.mockRejectedValue(apiError(500))
  await expect(page === "dashboard" ? dashboard() : OrgTeamRoute()).rejects.toThrow("NEXT_REDIRECT /sign-in")
})

it.each(["dashboard", "team"])("preserves the %s role check after an early data failure", async (page) => {
  api.getCurrentStaffSession.mockResolvedValue({ ...SESSION, role: "candidate" })
  api.getOrgPortalDashboard.mockRejectedValue(apiError(500))
  api.getOrgPortalStaff.mockRejectedValue(apiError(500))
  await expect(page === "dashboard" ? dashboard() : OrgTeamRoute()).rejects.toThrow("NEXT_NOT_FOUND")
})
