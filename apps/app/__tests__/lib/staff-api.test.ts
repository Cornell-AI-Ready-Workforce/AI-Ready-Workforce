import { beforeEach, describe, expect, it, vi } from "vitest"

const { mockRequireCurrentStaffSession, mockHeaders, mockNotFound } = vi.hoisted(() => ({
  mockRequireCurrentStaffSession: vi.fn(),
  mockHeaders: vi.fn(),
  mockNotFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND")
  }),
}))

vi.mock("server-only", () => ({}))
vi.mock("next/headers", () => ({ headers: mockHeaders }))
vi.mock("next/navigation", () => ({ notFound: mockNotFound }))
vi.mock("@/lib/staff-session", () => ({
  requireCurrentStaffSession: mockRequireCurrentStaffSession,
  readStoredStaffToken: vi.fn(async () => "staff-token"),
}))

import { requireStaffApiContext } from "@/lib/aiw/staff-api"

describe("requireStaffApiContext", () => {
  beforeEach(() => {
    mockHeaders.mockResolvedValue(new Headers({ "x-aiw-pathname": "/governance" }))
    mockRequireCurrentStaffSession.mockResolvedValue({ role: "hiring_manager", portal_features: ["governance"] })
  })

  it("answers a role outside the allowed set with the not-found page", async () => {
    await expect(requireStaffApiContext(["admin"])).rejects.toThrow("NEXT_NOT_FOUND")
    expect(mockNotFound).toHaveBeenCalledOnce()
  })
})
