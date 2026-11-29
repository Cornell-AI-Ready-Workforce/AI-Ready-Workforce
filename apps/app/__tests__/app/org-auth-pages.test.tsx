import { beforeEach, describe, expect, it, vi } from "vitest"

const { loadOrgPublic, loadStaffSetupContext, notFound } = vi.hoisted(() => ({
  loadOrgPublic: vi.fn(),
  loadStaffSetupContext: vi.fn(),
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND")
  }),
}))
vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }))
vi.mock("next/navigation", () => ({ notFound, useRouter: () => ({ replace: vi.fn() }) }))
vi.mock("@/lib/aiw/org-portal-loaders", () => ({ loadOrgPublic, loadStaffSetupContext }))

import SetupPage from "@/app/(org-auth)/setup/[token]/page"
import SignInPage from "@/app/(org-auth)/sign-in/page"
import { SetupLinkExpiredCard } from "@/components/portal/portal-auth"
import { StaffSetup, StaffSignIn } from "@/components/portal/staff-sign-in"
import { AiwApiError } from "@/lib/aiw/types"

const ACME = { name: "Acme", slug: "acme", allowed_email_domain: "acme.example", staff_auth_mode: "password" as const }

function apiError(status: number) {
  return new AiwApiError(`error: ${status}`, { status, errorCode: "error", errorDetail: "detail" })
}

const setup = (token = "k3F9qTzW7mYp2RbN8xVc4L") => SetupPage({ params: Promise.resolve({ token }) })

beforeEach(() => {
  vi.clearAllMocks()
  loadOrgPublic.mockResolvedValue(ACME)
})

describe("setup page", () => {
  it("renders the password form for a valid link", async () => {
    loadStaffSetupContext.mockResolvedValue({ email: "priya.raman@acme.example", expires_at: "2026-10-07T14:20:00Z", organization: ACME })

    const page = await setup()

    expect(page.type).toBe(StaffSetup)
    expect(page.props).toEqual({ orgName: "Acme", email: "priya.raman@acme.example", token: "k3F9qTzW7mYp2RbN8xVc4L" })
  })

  it("renders the expired card for a used, revoked or expired link (410)", async () => {
    loadStaffSetupContext.mockRejectedValue(apiError(410))

    const page = await setup()

    expect(page.type).toBe(SetupLinkExpiredCard)
    expect(page.props).toEqual({ orgName: "Acme" })
  })

  it("404s an unknown link", async () => {
    loadStaffSetupContext.mockRejectedValue(apiError(404))

    await expect(setup()).rejects.toThrow("NEXT_NOT_FOUND")
  })

  it("does not turn an outage into the expired card", async () => {
    loadStaffSetupContext.mockRejectedValue(apiError(503))

    await expect(setup()).rejects.toMatchObject({ status: 503 })
    expect(loadOrgPublic).not.toHaveBeenCalled()
  })
})

describe("sign-in page", () => {
  it("renders password sign-in with the org's email domain", async () => {
    const page = await SignInPage()

    expect(page.type).toBe(StaffSignIn)
    expect(page.props).toEqual({ orgName: "Acme", emailDomain: "acme.example" })
  })

  it("404s for an SSO organization", async () => {
    loadOrgPublic.mockResolvedValue({ ...ACME, staff_auth_mode: "sso" })

    await expect(SignInPage()).rejects.toThrow("NEXT_NOT_FOUND")
  })
})
