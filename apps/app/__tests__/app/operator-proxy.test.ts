import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { POST as mintOperatorToken } from "@/app/api/operator/token/route"
import { GET as getOperatorSession } from "@/app/api/operator/session/route"
import { GET as getOperatorOrganizations } from "@/app/api/operator/organizations/route"
import { GET as getOperatorSpend } from "@/app/api/operator/spend/route"
import { GET as getOperatorCandidateData } from "@/app/api/operator/candidate-data/route"

const BASE = "https://api.aiw.example.test"
const VALID_TOKEN_RESPONSE = {
  access_token: "op-jwt",
  token_type: "bearer",
  expires_at: "2026-08-10T12:00:00Z",
  kid: "kid-1",
}
const VALID_ORGANIZATIONS_RESPONSE = {
  items: [],
  total: 0,
  offset: 50,
  limit: 50,
}
const ZERO_SPEND_METRIC = {
  spend_usd: "0.0000000000",
  input_tokens: 0,
  output_tokens: 0,
  calls: 0,
  unpriced_calls: 0,
}
const SCORING_SPEND_METRIC = {
  spend_usd: "1.3000000003",
  input_tokens: 120,
  output_tokens: 40,
  calls: 2,
  unpriced_calls: 0,
}
const UNPRICED_SPEND_METRIC = { ...ZERO_SPEND_METRIC, calls: 1, unpriced_calls: 1 }
const TOTAL_SPEND_METRIC = { ...SCORING_SPEND_METRIC, calls: 3, unpriced_calls: 1 }

function spendResponse(days: 7 | 30 | 90 = 30) {
  const daily = Array.from({ length: days }, (_, index) => ({
    date: new Date(Date.UTC(2026, 9, 2 - days + index)).toISOString().slice(0, 10),
    total: index === 0 ? TOTAL_SPEND_METRIC : ZERO_SPEND_METRIC,
    by_category: {
      scoring: index === 0 ? SCORING_SPEND_METRIC : ZERO_SPEND_METRIC,
      custom_purpose: index === 0 ? UNPRICED_SPEND_METRIC : ZERO_SPEND_METRIC,
    },
  }))
  return {
    period: {
      days,
      from_date: daily[0].date,
      to_date: "2026-10-01",
      timezone: "America/New_York",
    },
    pricing_basis: "list_price_estimate",
    categories: ["scoring", "custom_purpose"],
    total: { ...TOTAL_SPEND_METRIC, missing_attribution_rejections: 2 },
    by_category: [
      { category: "scoring", ...SCORING_SPEND_METRIC },
      { category: "custom_purpose", ...UNPRICED_SPEND_METRIC },
    ],
    by_model: [
      { model_id: "openai/gpt-5.2", ...SCORING_SPEND_METRIC },
      { model_id: null, ...UNPRICED_SPEND_METRIC },
    ],
    by_organization: [
      {
        organization_id: "tenant-a",
        slug: "tenant-a",
        name: "Tenant A",
        status: "available",
        metric: TOTAL_SPEND_METRIC,
        error: null,
      },
      {
        organization_id: "tenant-b",
        slug: "tenant-b",
        name: "Tenant B",
        status: "error",
        metric: null,
        error: { code: "tenant_spend_read_failed", detail: "Tenant spend data is unavailable." },
      },
    ],
    daily,
  }
}
const VALID_SPEND_RESPONSE = spendResponse()

function jsonRequest(url: string, body: unknown, headers: Record<string, string> = {}): Request {
  return new Request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  })
}

describe("operator BFF proxy", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", BASE)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it("forwards the operator email and password without renaming them", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(
        Response.json({ ...VALID_TOKEN_RESPONSE, ignored: "drop-me" }, { status: 201 }),
      )
    vi.stubGlobal("fetch", apiFetch)

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "operator@cornell.edu",
        password: "shared-secret",
      }),
    )

    expect(response.status).toBe(201)
    await expect(response.json()).resolves.toEqual(VALID_TOKEN_RESPONSE)
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    expect(response.headers.get("X-Request-Id")).toBeTruthy()

    expect(apiFetch).toHaveBeenCalledTimes(1)
    const [url, init] = apiFetch.mock.calls[0]
    expect(url).toBe(`${BASE}/v1/auth/operator-token`)
    expect(init.method).toBe("POST")
    expect(init.cache).toBe("no-store")
    expect(init.redirect).toBe("error")
    expect(init.headers["Content-Type"]).toBe("application/json")
    expect(JSON.parse(init.body)).toEqual({
      email: "operator@cornell.edu",
      password: "shared-secret",
    })
  })

  it("rejects a mint request missing the subject or credential without calling the backend", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "")
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", { email: "op@cornell.edu" }),
    )

    expect(response.status).toBe(400)
    await expect(response.json()).resolves.toEqual({
      code: "operator_request_invalid",
      detail: "Operator request is invalid.",
    })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("rejects null and invalid expiry mint payloads without calling the backend", async () => {
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)

    const nullResponse = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", null),
    )
    const expiryResponse = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "op@cornell.edu",
        password: "secret",
        expiresInSeconds: 0,
      }),
    )

    expect(nullResponse.status).toBe(400)
    expect(expiryResponse.status).toBe(400)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("maps an upstream mint rejection to an allowlisted sanitized error", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(
        Response.json(
          {
            detail: "Invalid operator credentials",
            stack: "secret upstream stack",
            access_token: "must-not-leak",
          },
          { status: 401 },
        ),
      )
    vi.stubGlobal("fetch", apiFetch)

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "op@cornell.edu",
        password: "wrong",
      }),
    )

    expect(response.status).toBe(401)
    const responseBody = await response.text()
    expect(JSON.parse(responseBody)).toEqual({
      code: "invalid_operator_credentials",
      detail: "Invalid email or password.",
    })
    expect(responseBody).not.toContain("stack")
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    expect(apiFetch).toHaveBeenCalledTimes(1)
  })

  it("preserves a sanitized 4xx status without forwarding its body", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(Response.json({ detail: [{ input: "private" }] }, { status: 422 }))
    vi.stubGlobal("fetch", apiFetch)

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "op@cornell.edu",
        password: "secret",
      }),
    )

    expect(response.status).toBe(422)
    await expect(response.json()).resolves.toEqual({
      code: "operator_request_invalid",
      detail: "Operator request is invalid.",
    })
  })

  it("reports a disabled upstream mint endpoint without exposing its body", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(
        Response.json({ detail: "Not Found", internal: "disabled" }, { status: 404 }),
      )
    vi.stubGlobal("fetch", apiFetch)

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "op@cornell.edu",
        password: "secret",
      }),
    )

    expect(response.status).toBe(404)
    await expect(response.json()).resolves.toEqual({
      code: "operator_mint_unavailable",
      detail: "Operator sign-in is unavailable.",
    })
  })

  it("forwards the operator Bearer token on the session read", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(
        Response.json({ subject: "op@x.edu", actor_type: "platform_operator" }, { status: 200 }),
      )
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorSession(
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual({
      subject: "op@x.edu",
      actor_type: "platform_operator",
    })
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    const [url, init] = apiFetch.mock.calls[0]
    expect(url).toBe(`${BASE}/v1/operator/session`)
    expect(init.headers.Authorization).toBe("Bearer op-jwt")
    expect(init.redirect).toBe("error")
  })

  it("rejects a read before resolving backend configuration", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "")
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorSession(
      new Request("https://app.test/api/operator/session"),
    )

    expect(response.status).toBe(401)
    await expect(response.json()).resolves.toEqual({
      code: "operator_sign_in_required",
      detail: "Operator sign-in required.",
    })
    expect(response.headers.get("X-Request-Id")).toBeTruthy()

    const malformedAuthorization = await getOperatorSession(
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Basic not-an-operator-token" },
      }),
    )
    expect(malformedAuthorization.status).toBe(401)
    await expect(malformedAuthorization.json()).resolves.toEqual({
      code: "operator_sign_in_required",
      detail: "Operator sign-in required.",
    })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("forwards offset/limit and the Bearer token on the organizations read", async () => {
    const apiFetch = vi
      .fn()
      .mockResolvedValue(
        Response.json(
          { ...VALID_ORGANIZATIONS_RESPONSE, ignored: "drop-me" },
          { status: 200 },
        ),
      )
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?offset=50&limit=50", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual(VALID_ORGANIZATIONS_RESPONSE)
    const [url, init] = apiFetch.mock.calls[0]
    expect(url).toBe(`${BASE}/v1/operator/organizations?offset=50&limit=50`)
    expect(init.headers.Authorization).toBe("Bearer op-jwt")
  })

  it.each([undefined, 7] as const)("passes spend v2 unchanged with days=%s", async (days) => {
    const body = spendResponse(days)
    const apiFetch = vi.fn().mockResolvedValue(Response.json(body))
    vi.stubGlobal("fetch", apiFetch)
    const query = days === undefined ? "" : `?days=${days}`

    const response = await getOperatorSpend(
      new Request(`https://app.test/api/operator/spend${query}`, {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual(body)
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    const [url, init] = apiFetch.mock.calls[0]
    expect(url).toBe(`${BASE}/v1/operator/spend${query}`)
    expect(init.headers.Authorization).toBe("Bearer op-jwt")
    expect(init.cache).toBe("no-store")
  })

  it("accepts a zero-filled spend window without categories or organizations", async () => {
    const body = {
      ...VALID_SPEND_RESPONSE,
      categories: [],
      total: { ...ZERO_SPEND_METRIC, missing_attribution_rejections: 0 },
      by_category: [],
      by_model: [],
      by_organization: [],
      daily: VALID_SPEND_RESPONSE.daily.map(({ date }) => ({
        date,
        total: ZERO_SPEND_METRIC,
        by_category: {},
      })),
    }
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json(body)))
    const response = await getOperatorSpend(new Request("https://app.test/api/operator/spend", {
      headers: { Authorization: "Bearer op-jwt" },
    }))
    expect(response.status).toBe(200)
    await expect(response.json()).resolves.toEqual(body)
  })

  it.each(["days=14", "days=7.0", "days=7&days=30"])(
    "rejects invalid spend query %s without calling the backend", async (query) => {
      const apiFetch = vi.fn().mockResolvedValue(Response.json(VALID_SPEND_RESPONSE))
      vi.stubGlobal("fetch", apiFetch)
      const response = await getOperatorSpend(new Request(`https://app.test/api/operator/spend?${query}`, {
        headers: { Authorization: "Bearer op-jwt" },
      }))
      expect(response.status).toBe(400)
      await expect(response.json()).resolves.toEqual({
        code: "operator_request_invalid",
        detail: "days must be a single value: 7, 30, or 90.",
      })
      expect(apiFetch).not.toHaveBeenCalled()
    },
  )

  it("preserves a spend 503 with a specific sanitized detail", async () => {
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({
      detail: "private database cause",
      traceback: "secret credentials",
    }, { status: 503 })))
    const response = await getOperatorSpend(new Request("https://app.test/api/operator/spend", {
      headers: { Authorization: "Bearer op-jwt" },
    }))
    expect(response.status).toBe(503)
    await expect(response.json()).resolves.toEqual({
      code: "operator_spend_unavailable",
      detail: "Operator spend data is temporarily unavailable.",
    })
    expect(response.headers.get("X-Request-Id")).toBeTruthy()
    expect(JSON.stringify(errorLog.mock.calls)).not.toMatch(/private database cause|secret credentials/)
  })

  it("forwards raw candidate data as a no-store ZIP download", async () => {
    const zip = new Uint8Array([0x50, 0x4b, 0x03, 0x04])
    const apiFetch = vi.fn().mockResolvedValue(
      new Response(zip, {
        headers: { "Content-Type": "application/zip" },
      }),
    )
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorCandidateData(
      new Request("https://app.test/api/operator/candidate-data", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(200)
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(zip)
    expect(response.headers.get("Content-Type")).toBe("application/zip")
    expect(response.headers.get("Content-Disposition")).toBe(
      'attachment; filename="aiw-candidate-data.zip"',
    )
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    const [url, init] = apiFetch.mock.calls[0]
    expect(url).toBe(`${BASE}/v1/operator/candidate-data.zip`)
    expect(init.headers.Authorization).toBe("Bearer op-jwt")
    expect(init.cache).toBe("no-store")
  })

  it("rejects unauthenticated spend before reading config", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "")
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)

    const unauthorized = await getOperatorSpend(
      new Request("https://app.test/api/operator/spend"),
    )

    expect(unauthorized.status).toBe(401)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it.each([
    ["numeric money", { total: { ...VALID_SPEND_RESPONSE.total, spend_usd: 1.3 } }],
    ["negative integer", { total: { ...VALID_SPEND_RESPONSE.total, calls: -1 } }],
    ["missing daily category", { daily: VALID_SPEND_RESPONSE.daily.map((day) => ({
      ...day, by_category: { scoring: SCORING_SPEND_METRIC },
    })) }],
    ["unknown category key", { by_category: [{ ...VALID_SPEND_RESPONSE.by_category[0], category: "other" }, VALID_SPEND_RESPONSE.by_category[1]] }],
    ["categories out of order", { categories: ["custom_purpose", "scoring"] }],
    ["missing day", { daily: VALID_SPEND_RESPONSE.daily.slice(1) }],
    ["wrong timezone", { period: { ...VALID_SPEND_RESPONSE.period, timezone: "UTC" } }],
    ["wrong pricing basis", { pricing_basis: "billed" }],
    ["available without metric", { by_organization: [{ ...VALID_SPEND_RESPONSE.by_organization[0], metric: null }] }],
    ["error with metric", { by_organization: [{ ...VALID_SPEND_RESPONSE.by_organization[1], metric: TOTAL_SPEND_METRIC }] }],
    ["unsupported organization status", { by_organization: [{ ...VALID_SPEND_RESPONSE.by_organization[1], status: "unavailable" }] }],
  ])("rejects malformed spend v2: %s", async (_name, patch) => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ ...VALID_SPEND_RESPONSE, ...patch })))

    const invalid = await getOperatorSpend(
      new Request("https://app.test/api/operator/spend", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(invalid.status).toBe(502)
    await expect(invalid.json()).resolves.toEqual({
      code: "operator_upstream_invalid_response",
      detail: "Operator API returned an invalid response.",
    })
  })

  it("rejects malformed and over-limit organization pagination", async () => {
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)

    const malformed = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?offset=not-a-number&limit=50", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )
    const overLimit = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?offset=0&limit=101", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )
    const emptyOffset = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?offset=&limit=50", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )
    const duplicateLimit = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?limit=50&limit=100", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(malformed.status).toBe(400)
    expect(overLimit.status).toBe(400)
    expect(emptyOffset.status).toBe(400)
    expect(duplicateLimit.status).toBe(400)
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("returns a generic request-tagged error when the backend base URL is not configured", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "")
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => undefined)

    const response = await getOperatorSession(
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(500)
    await expect(response.json()).resolves.toEqual({
      code: "operator_api_unconfigured",
      detail: "Operator API is not configured.",
    })
    expect(response.headers.get("X-Request-Id")).toBeTruthy()
    expect(response.headers.get("Cache-Control")).toBe("private, no-store, max-age=0")
    expect(errorLog).toHaveBeenCalledWith(
      "Operator proxy failure",
      expect.objectContaining({ detail: "Error: Missing AIW_API_BASE_URL" }),
    )
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("returns the same generic error for a malformed backend base URL", async () => {
    vi.stubEnv("AIW_API_BASE_URL", "file:///private/backend")
    const apiFetch = vi.fn()
    vi.stubGlobal("fetch", apiFetch)
    vi.spyOn(console, "error").mockImplementation(() => undefined)

    const response = await getOperatorSession(
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(500)
    await expect(response.json()).resolves.toEqual({
      code: "operator_api_unconfigured",
      detail: "Operator API is not configured.",
    })
    expect(apiFetch).not.toHaveBeenCalled()
  })

  it("maps network and upstream 5xx failures to a sanitized 502", async () => {
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => undefined)
    const apiFetch = vi
      .fn()
      .mockRejectedValueOnce(new Error("connect ECONNREFUSED internal-host"))
      .mockResolvedValueOnce(
        new Response("Traceback: database password", {
          status: 503,
          headers: { "Content-Type": "text/plain" },
        }),
      )
    vi.stubGlobal("fetch", apiFetch)
    const request = () =>
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Bearer op-jwt" },
      })

    const networkResponse = await getOperatorSession(request())
    const upstreamResponse = await getOperatorSession(request())

    for (const response of [networkResponse, upstreamResponse]) {
      expect(response.status).toBe(502)
      await expect(response.json()).resolves.toEqual({
        code: "operator_upstream_unreachable",
        detail: "Operator API is unavailable.",
      })
      expect(response.headers.get("X-Request-Id")).toBeTruthy()
    }
    expect(errorLog).toHaveBeenCalledWith(
      "Operator proxy failure",
      expect.objectContaining({ detail: "Error: connect ECONNREFUSED internal-host" }),
    )
    expect(JSON.stringify(errorLog.mock.calls)).not.toContain("database password")
  })

  it("never writes an operator password into server logs on upstream failure", async () => {
    const errorLog = vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 503 })))
    const password = ["must", "not", "be", "logged"].join("-")

    const response = await mintOperatorToken(
      jsonRequest("https://app.test/api/operator/token", {
        email: "op@cornell.edu",
        password,
      }),
    )

    expect(response.status).toBe(502)
    expect(JSON.stringify(errorLog.mock.calls)).not.toContain(password)
  })

  it("rejects an invalid successful upstream body instead of passing it through", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    const apiFetch = vi
      .fn()
      .mockResolvedValue(Response.json({ subject: "op@x.edu", stack: "not a session" }))
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorSession(
      new Request("https://app.test/api/operator/session", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(502)
    await expect(response.json()).resolves.toEqual({
      code: "operator_upstream_invalid_response",
      detail: "Operator API returned an invalid response.",
    })
  })

  it("rejects malformed nested organization data in a successful response", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined)
    const apiFetch = vi.fn().mockResolvedValue(
      Response.json({
        items: [
          {
            organization_id: "org-1",
            slug: "org-1",
            name: "Org 1",
            kind: "customer",
            isolation_tier: "shared",
            status: "available",
            health: { status: "ok", latency_ms: 4.5, detail: {} },
            usage: { window_days: 30, sessions: 1, emails_sent: 2, reports_available: 3 },
            error: null,
          },
        ],
        total: 1,
        offset: 0,
        limit: 50,
      }),
    )
    vi.stubGlobal("fetch", apiFetch)

    const response = await getOperatorOrganizations(
      new Request("https://app.test/api/operator/organizations?offset=0&limit=50", {
        headers: { Authorization: "Bearer op-jwt" },
      }),
    )

    expect(response.status).toBe(502)
    await expect(response.json()).resolves.toEqual({
      code: "operator_upstream_invalid_response",
      detail: "Operator API returned an invalid response.",
    })
  })
})
