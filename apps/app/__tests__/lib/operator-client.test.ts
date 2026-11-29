import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  clearStoredOperatorSession,
  downloadOperatorCandidateData,
  fetchOperatorAssessmentRuns,
  fetchOperatorOrganizationEntry,
  fetchOperatorOrganizations,
  fetchOperatorPortalViewDashboard,
  fetchOperatorSession,
  fetchOperatorSpend,
  mintOperatorToken,
  OperatorApiError,
  readStoredOperatorSession,
  replaceOperatorOrganizationEntry,
  storeOperatorSession,
  updateOperatorOrganization,
} from "@/lib/aiw/operator-client"
import type { AuthTokenResponse } from "@/lib/aiw/types"

const STORAGE_KEY = "aiw.operator.session"
const TOKEN_RESPONSE: AuthTokenResponse = {
  access_token: "op-jwt",
  token_type: "bearer",
  expires_at: "2026-08-10T12:00:00Z",
  kid: "kid-1",
}

describe("operator token storage (sessionStorage only)", () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-08-10T11:00:00Z"))
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it("stores the token and expiry in sessionStorage, never localStorage", () => {
    storeOperatorSession(TOKEN_RESPONSE)

    expect(readStoredOperatorSession()).toEqual({
      status: "active",
      token: "op-jwt",
      expiresAt: "2026-08-10T12:00:00Z",
    })
    expect(window.sessionStorage.getItem(STORAGE_KEY)).toContain("op-jwt")
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull()
    expect(window.localStorage.length).toBe(0)
  })

  it("clears an expired token during hydration and reports expiry explicitly", () => {
    storeOperatorSession(TOKEN_RESPONSE)
    vi.setSystemTime(new Date("2026-08-10T12:00:01Z"))

    expect(readStoredOperatorSession()).toEqual({ status: "expired" })
    expect(window.sessionStorage.getItem(STORAGE_KEY)).toBeNull()
  })

  it("clears invalid stored session data instead of silently using it", () => {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ token: "op-jwt" }))

    expect(readStoredOperatorSession()).toEqual({ status: "invalid" })
    expect(window.sessionStorage.getItem(STORAGE_KEY)).toBeNull()
  })

  it("clears the stored operator session", () => {
    storeOperatorSession(TOKEN_RESPONSE)
    clearStoredOperatorSession()

    expect(readStoredOperatorSession()).toEqual({ status: "signed_out" })
    expect(window.sessionStorage.getItem(STORAGE_KEY)).toBeNull()
  })
})

describe("operator client requests", () => {
  afterEach(() => {
    vi.unstubAllGlobals()
  })

  it("mints a token by posting email + password to the BFF without caching", async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json(TOKEN_RESPONSE, { status: 201 }))
    vi.stubGlobal("fetch", fetchMock)

    const result = await mintOperatorToken({ email: "op@cornell.edu", password: "secret" })

    expect(result).toEqual(TOKEN_RESPONSE)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/operator/token")
    expect(init.method).toBe("POST")
    expect(init.cache).toBe("no-store")
    expect(JSON.parse(init.body)).toEqual({ email: "op@cornell.edu", password: "secret" })
  })

  it("sends the Bearer token and bounded offset/limit without caching", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({ items: [], total: 0, offset: 0, limit: 50 }, { status: 200 }),
      )
      .mockResolvedValueOnce(
        Response.json({ subject: "op@x.edu", actor_type: "platform_operator" }, { status: 200 }),
      )
    vi.stubGlobal("fetch", fetchMock)

    const controller = new AbortController()
    await fetchOperatorOrganizations("op-jwt", { offset: 0, limit: 50 }, controller.signal)
    await fetchOperatorSession("op-jwt")

    const [organizationsUrl, organizationsInit] = fetchMock.mock.calls[0]
    expect(organizationsUrl).toBe("/api/operator/organizations?offset=0&limit=50")
    expect(organizationsInit.headers.Authorization).toBe("Bearer op-jwt")
    expect(organizationsInit.cache).toBe("no-store")
    expect(organizationsInit.signal).toBe(controller.signal)
    expect(fetchMock.mock.calls[1][1].cache).toBe("no-store")
  })

  it.each([undefined, 7] as const)("fetches spend v2 with days=%s without caching", async (days) => {
    const metric = {
      spend_usd: "0.0000000000",
      input_tokens: 0,
      output_tokens: 0,
      calls: 0,
      unpriced_calls: 0,
    }
    const windowDays = days ?? 30
    const daily = Array.from({ length: windowDays }, (_, index) => ({
      date: new Date(Date.UTC(2026, 9, 2 - windowDays + index)).toISOString().slice(0, 10),
      total: metric,
      by_category: {},
    }))
    const body = {
      period: {
        days: windowDays,
        from_date: daily[0].date,
        to_date: "2026-10-01",
        timezone: "America/New_York",
      },
      pricing_basis: "list_price_estimate",
      categories: [],
      total: { ...metric, missing_attribution_rejections: 0 },
      by_category: [],
      by_model: [],
      by_organization: [],
      daily,
    }
    const fetchMock = vi.fn().mockResolvedValue(Response.json(body))
    vi.stubGlobal("fetch", fetchMock)

    await expect(fetchOperatorSpend("op-jwt", days)).resolves.toEqual(body)

    expect(fetchMock).toHaveBeenCalledWith(
      days === undefined ? "/api/operator/spend" : `/api/operator/spend?days=${days}`,
      { headers: { Authorization: "Bearer op-jwt" }, cache: "no-store" },
    )
  })

  it("surfaces the allowlisted error code and detail from the BFF", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json(
        {
          code: "invalid_operator_credentials",
          detail: "Invalid email or password.",
        },
        { status: 401 },
      ),
    )
    vi.stubGlobal("fetch", fetchMock)

    const request = mintOperatorToken({ email: "op@cornell.edu", password: "wrong" })
    await expect(request).rejects.toMatchObject({
      status: 401,
      errorCode: "invalid_operator_credentials",
      errorDetail: "Invalid email or password.",
    })
    await expect(request).rejects.toBeInstanceOf(OperatorApiError)
  })

  it("downloads all raw candidate data with the operator token", async () => {
    const zip = new Uint8Array([0x50, 0x4b, 0x03, 0x04])
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(zip, {
        headers: {
          "Content-Type": "application/zip",
          "Content-Disposition": 'attachment; filename="aiw-candidate-data.zip"',
        },
      }),
    )
    vi.stubGlobal("fetch", fetchMock)

    const result = await downloadOperatorCandidateData("op-jwt")

    expect(new Uint8Array(await result.blob.arrayBuffer())).toEqual(zip)
    expect(result.filename).toBe("aiw-candidate-data.zip")
    expect(fetchMock).toHaveBeenCalledWith("/api/operator/candidate-data", {
      headers: { Authorization: "Bearer op-jwt" },
      cache: "no-store",
    })
  })

  it("lists assessment runs through the authenticated BFF", async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ items: [] }))
    vi.stubGlobal("fetch", fetchMock)

    await expect(fetchOperatorAssessmentRuns("op-jwt", "org_acme")).resolves.toEqual({
      items: [],
    })

    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/operator/organizations/org_acme/assessment-runs",
    )
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer op-jwt")
  })

  it("leaves the portal-view dashboard group to the API unless one is picked", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(Response.json({})))
    vi.stubGlobal("fetch", fetchMock)

    await fetchOperatorPortalViewDashboard("op-jwt", "org-acme", { range: 30 })
    await fetchOperatorPortalViewDashboard("op-jwt", "org-acme", { range: 7, group: "scn:fam-1" })

    expect(fetchMock.mock.calls[0][0]).toBe("/api/operator/organizations/org-acme/portal-view/dashboard?range=30")
    expect(fetchMock.mock.calls[1][0]).toBe(
      "/api/operator/organizations/org-acme/portal-view/dashboard?range=7&group=scn%3Afam-1",
    )
  })

  it("sends the organization edit as PATCH and the entry as a full PUT", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(Response.json({})))
    vi.stubGlobal("fetch", fetchMock)
    const entry = { study_entry_run_id: "run-1", open_entry_run_id: null, study_completion_redirect_url: null, study_completion_code: null }

    await updateOperatorOrganization("op-jwt", "org/x", { status: "suspended" })
    await fetchOperatorOrganizationEntry("op-jwt", "org/x")
    await replaceOperatorOrganizationEntry("op-jwt", "org/x", entry)

    expect(fetchMock.mock.calls.map(([url, init]) => [url, init.method, init.body])).toEqual([
      ["/api/operator/organizations/org%2Fx", "PATCH", JSON.stringify({ status: "suspended" })],
      ["/api/operator/organizations/org%2Fx/entry", "GET", undefined],
      ["/api/operator/organizations/org%2Fx/entry", "PUT", JSON.stringify(entry)],
    ])
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe("Bearer op-jwt")
  })
})
