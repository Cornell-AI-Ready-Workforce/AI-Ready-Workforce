import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies } = vi.hoisted(() => ({ mockCookies: vi.fn() }))
vi.mock("next/headers", () => ({ cookies: mockCookies }))

import { createCandidateRouteHandler } from "@/app/api/candidate/_lib/proxy"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"

describe("candidate GET proxy deadline", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_API_BASE_URL", "https://api.test")
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    const values = candidateSessionCookies("session-1")
    mockCookies.mockResolvedValue({ get: (name: string) => ({ value: values[name] }) })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
    vi.unstubAllEnvs()
  })

  it.each(["headers", "body"])("returns a sanitized 504 when the GET times out reading %s", async (phase) => {
    const deadline = new AbortController()
    const timeout = vi.spyOn(AbortSignal, "timeout").mockReturnValue(deadline.signal)
    const apiFetch = vi.fn(async (_url: string, init: RequestInit) => {
      const fail = async () => {
        deadline.abort(new DOMException("private upstream address", "TimeoutError"))
        init.signal?.throwIfAborted()
        return { items: [] }
      }
      if (phase === "headers") return Response.json(await fail())
      const response = Response.json({ items: [] })
      vi.spyOn(response, "json").mockImplementation(fail)
      return response
    })
    vi.stubGlobal("fetch", apiFetch)

    const response = await createCandidateRouteHandler("workspace/artifacts")(
      new Request("https://app.test/api/candidate/session-1/workspace/artifacts"),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(504)
    expect(timeout).toHaveBeenCalledExactlyOnceWith(15000)
    await expect(response.json()).resolves.toEqual({
      detail: "The assessment service is temporarily unavailable. Try again.",
      error_code: "candidate_service_unavailable",
      request_id: response.headers.get("X-Request-Id"),
    })
  })

  it.each(["headers", "body"])("forwards caller cancellation during %s without a failure log", async (phase) => {
    const caller = new AbortController()
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined)
    const apiFetch = vi.fn(async (_url: string, init: RequestInit) => {
      const disconnect = async () => {
        caller.abort(Object.assign(new Error(), { name: "ResponseAborted" }))
        init.signal?.throwIfAborted()
        return { items: [] }
      }
      if (phase === "headers") return Response.json(await disconnect())
      const response = Response.json({ items: [] })
      vi.spyOn(response, "json").mockImplementation(disconnect)
      return response
    })
    vi.stubGlobal("fetch", apiFetch)

    const response = await createCandidateRouteHandler("workspace/artifacts")(
      new Request("https://app.test/api/candidate/session-1/workspace/artifacts", { signal: caller.signal }),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    // Check outside fetch too: the proxy catches errors thrown inside fetch.
    expect(apiFetch.mock.calls[0][1].signal?.aborted).toBe(true)
    expect(apiFetch.mock.calls[0][1].signal?.reason).toBe(caller.signal.reason)
    expect(response.status).toBe(502)
    expect(log).not.toHaveBeenCalled()
  })

  it.each(["workspace/assistant/turn", "workspace/dictation/transcribe"])("leaves long POST %s without a GET deadline", async (subPath) => {
    const timeout = vi.spyOn(AbortSignal, "timeout")
    const apiFetch = vi.fn().mockResolvedValue(Response.json({ ok: true }))
    vi.stubGlobal("fetch", apiFetch)

    const response = await createCandidateRouteHandler(subPath)(
      new Request(`https://app.test/api/candidate/session-1/${subPath}`, {
        method: "POST", headers: { "X-CSRF-Token": "csrf-session-1" }, body: "body",
      }),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(200)
    expect(apiFetch.mock.calls[0][1].signal).toBeUndefined()
    expect(timeout).not.toHaveBeenCalled()
  })

  it("passes a 202 running turn answer through unchanged (L607)", async () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined)
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ kind: "running", turn_id: "turn-1" }, { status: 202 })))

    const response = await createCandidateRouteHandler("workspace/assistant/turn")(
      new Request("https://app.test/api/candidate/session-1/workspace/assistant/turn", {
        method: "POST", headers: { "X-CSRF-Token": "csrf-session-1" }, body: "body",
      }),
      { params: Promise.resolve({ sessionId: "session-1" }) },
    )

    expect(response.status).toBe(202)
    await expect(response.json()).resolves.toEqual({ kind: "running", turn_id: "turn-1" })
    expect(log).not.toHaveBeenCalled()
  })
})
