import { afterEach, describe, expect, it, vi } from "vitest"

import { signSessionBinding, verifySessionBinding } from "@/lib/aiw/session-binding"

describe("session-binding", () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it("signs and verifies a session binding", () => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    const sessionId = "session-123"
    const signature = signSessionBinding(sessionId)
    expect(signature).toHaveLength(64)
    expect(verifySessionBinding(sessionId, signature)).toBe(true)
  })

  it("rejects mismatched session binding signatures", () => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "b".repeat(64))
    const signature = signSessionBinding("session-123")
    expect(verifySessionBinding("session-999", signature)).toBe(false)
  })

  it("rejects missing or weak session binding secrets", () => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "test-secret")

    expect(() => signSessionBinding("session-123")).toThrow(
      "AIW_SESSION_BINDING_SECRET must be a 64-character hex secret",
    )
  })
})
