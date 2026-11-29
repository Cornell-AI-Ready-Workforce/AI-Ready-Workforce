import { renderHook } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest"

const { mockRefresh } = vi.hoisted(() => ({ mockRefresh: vi.fn() }))

vi.mock("next/navigation", () => {
  const router = { refresh: mockRefresh }
  return { useRouter: () => router }
})

import { useConditionalRefresh } from "@/hooks/use-conditional-refresh"

const PATH = "/api/candidate/session-1/scoring-job"

function reply(status: number, etag?: string): Response {
  return new Response(null, { status, headers: etag ? { ETag: etag } : {} })
}

describe("useConditionalRefresh", () => {
  let fetchMock: Mock<(url: string, init?: RequestInit) => Promise<Response>>

  beforeEach(() => {
    mockRefresh.mockReset()
    fetchMock = vi.fn()
    vi.stubGlobal("fetch", fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function sentValidators(): (string | undefined)[] {
    return fetchMock.mock.calls.map(([, init]) => (init?.headers as Record<string, string>)["If-None-Match"])
  }

  it("refreshes the page when the read answers 200", async () => {
    fetchMock.mockResolvedValue(reply(200, '"v1"'))
    const { result } = renderHook(() => useConditionalRefresh(PATH))

    await result.current()
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(PATH, expect.objectContaining({ cache: "no-store" }))
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it.each([
    ["answers 200", (abort: () => void) => fetchMock.mockImplementation(async () => (abort(), reply(200, '"v1"')))],
    ["rejects", (abort: () => void) => fetchMock.mockImplementation(async () => (abort(), Promise.reject(new DOMException("aborted", "AbortError"))))],
  ])("drops a read that %s after its signal aborted", async (_name, settle) => {
    const controller = new AbortController()
    settle(() => controller.abort())
    const { result } = renderHook(() => useConditionalRefresh(PATH))

    await result.current(controller.signal)
    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(PATH, expect.objectContaining({ signal: controller.signal }))
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it("skips the page refresh when the read answers 304", async () => {
    fetchMock.mockResolvedValueOnce(reply(200, '"v1"')).mockResolvedValueOnce(reply(304, '"v1"'))
    const { result } = renderHook(() => useConditionalRefresh(PATH))

    await result.current()
    await result.current()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(mockRefresh).toHaveBeenCalledOnce()
  })

  it("sends the ETag of the latest 200 in If-None-Match on the next read", async () => {
    fetchMock
      .mockResolvedValueOnce(reply(200, '"v1"'))
      .mockResolvedValueOnce(reply(200, '"v2"'))
      .mockResolvedValueOnce(reply(304, '"v2"'))
    const { result } = renderHook(() => useConditionalRefresh(PATH))

    await result.current()
    await result.current()
    await result.current()
    expect(sentValidators()).toEqual([undefined, '"v1"', '"v2"'])
  })

  it.each([
    ["an unavailable service (502)", () => Promise.resolve(reply(502))],
    ["a network failure", () => Promise.reject(new TypeError("Failed to fetch"))],
  ])("refreshes the page after %s", async (_case, respond) => {
    fetchMock.mockImplementation(respond)
    const { result } = renderHook(() => useConditionalRefresh(PATH))

    await result.current()
    expect(mockRefresh).toHaveBeenCalledOnce()
  })
})
