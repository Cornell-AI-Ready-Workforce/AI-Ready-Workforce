import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { OperatorConsole } from "@/components/operator/operator-console"

const {
  readStoredOperatorSession,
  storeOperatorSession,
  clearStoredOperatorSession,
  fetchOperatorSession,
  fetchOperatorOrganization,
  fetchOperatorOrganizationActivity,
  fetchOperatorAssessmentRuns,
} = vi.hoisted(() => ({
  readStoredOperatorSession: vi.fn(),
  storeOperatorSession: vi.fn(),
  clearStoredOperatorSession: vi.fn(),
  fetchOperatorSession: vi.fn(),
  fetchOperatorOrganization: vi.fn(),
  fetchOperatorOrganizationActivity: vi.fn(),
  fetchOperatorAssessmentRuns: vi.fn(),
}))

vi.mock("@/lib/aiw/operator-client", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/aiw/operator-client")>()
  return {
    ...actual,
    readStoredOperatorSession,
    storeOperatorSession,
    clearStoredOperatorSession,
    fetchOperatorSession,
    fetchOperatorOrganization,
    fetchOperatorOrganizationActivity,
    fetchOperatorAssessmentRuns,
  }
})

import { OperatorApiError } from "@/lib/aiw/operator-client"

const ORGANIZATION = {
  organization_id: "org_ilr",
  slug: "cornell-ilr",
  name: "Cornell ILR Pilot",
  kind: "customer",
  isolation_tier: "shared",
  status: "available",
  health: { status: "ok", latency_ms: 12, detail: {} },
  usage: { window_days: 30, sessions: 16, emails_sent: 40, reports_available: 9 },
  error: null,
}
function activeSession() {
  return {
    status: "active" as const,
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
  }
}

function renderConsole({ seedOperatorCache = false }: { seedOperatorCache?: boolean } = {}) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { gcTime: Infinity, retry: false } },
  })
  if (seedOperatorCache) {
    queryClient.setQueryData(["operator", "organization", "stale"], ORGANIZATION)
  }
  const result = render(
    <QueryClientProvider client={queryClient}>
      <OperatorConsole organizationId="org_ilr" />
    </QueryClientProvider>,
  )
  return { ...result, queryClient }
}

describe("OperatorConsole (sessionStorage gate)", () => {
  beforeEach(() => {
    readStoredOperatorSession.mockReset()
    storeOperatorSession.mockReset()
    clearStoredOperatorSession.mockReset()
    fetchOperatorSession.mockReset()
    fetchOperatorOrganization.mockReset()
    fetchOperatorOrganizationActivity.mockReset()
    fetchOperatorAssessmentRuns.mockReset()
    fetchOperatorSession.mockResolvedValue({ subject: "op@x.edu", actor_type: "platform_operator" })
    fetchOperatorOrganization.mockResolvedValue(ORGANIZATION)
    fetchOperatorOrganizationActivity.mockResolvedValue({
      organization_id: "org_ilr",
      status: "available",
      activity: null,
      error: null,
    })
    fetchOperatorAssessmentRuns.mockResolvedValue({ items: [] })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it("shows the sign-in form when sessionStorage holds no operator session", async () => {
    readStoredOperatorSession.mockReturnValue({ status: "signed_out" })
    renderConsole()

    expect(await screen.findByLabelText("Email")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /sign in/i })).toBeInTheDocument()
  })

  it("shows the dashboard for an active stored operator session", async () => {
    readStoredOperatorSession.mockReturnValue(activeSession())
    renderConsole()

    expect(await screen.findByText("AI-Ready Workforce")).toBeInTheDocument()
    expect(screen.getByText("Operations")).toBeInTheDocument()
    await waitFor(() => expect(fetchOperatorOrganization).toHaveBeenCalledWith("op-jwt", "org_ilr", expect.any(AbortSignal)))
  })

  it("never includes the bearer token in query keys and signs out with a full load", async () => {
    const replace = vi.fn()
    const originalLocation = window.location
    Object.defineProperty(window, "location", { value: { ...originalLocation, replace }, writable: true })
    readStoredOperatorSession.mockReturnValue(activeSession())
    const { queryClient } = renderConsole()
    await waitFor(() => expect(fetchOperatorOrganization).toHaveBeenCalledTimes(1))

    for (const query of queryClient.getQueryCache().getAll()) {
      expect(JSON.stringify(query.queryKey)).not.toContain("op-jwt")
      expect(JSON.stringify(query.state.data ?? null)).not.toContain("op-jwt")
    }

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }))
    expect(clearStoredOperatorSession).toHaveBeenCalledTimes(1)
    expect(queryClient.getQueryCache().findAll({ queryKey: ["operator"] })).toHaveLength(0)
    // Activity keeps other operator pages (staff lists, setup links) mounted; only a full load drops them.
    expect(replace).toHaveBeenCalledWith("/operator")
    Object.defineProperty(window, "location", { value: originalLocation, writable: true })
  })

  it("clears storage and cache immediately on a 401, then shows expiry", async () => {
    readStoredOperatorSession.mockReturnValue(activeSession())
    fetchOperatorSession.mockRejectedValue(
      new OperatorApiError("Operator session expired.", 401, "operator_session_expired"),
    )
    const { queryClient } = renderConsole()

    expect(await screen.findByText("Your operator session has expired.")).toBeInTheDocument()
    expect(clearStoredOperatorSession).toHaveBeenCalledTimes(1)
    expect(queryClient.getQueryCache().findAll({ queryKey: ["operator"] })).toHaveLength(0)
    expect(fetchOperatorOrganization).not.toHaveBeenCalled()
  })

  it("shows expiry explicitly when the stored token expired before hydration", async () => {
    readStoredOperatorSession.mockReturnValue({ status: "expired" })
    const { queryClient } = renderConsole({ seedOperatorCache: true })

    expect(await screen.findByText("Your operator session has expired.")).toBeInTheDocument()
    expect(fetchOperatorSession).not.toHaveBeenCalled()
    expect(queryClient.getQueryCache().findAll({ queryKey: ["operator"] })).toHaveLength(0)
  })

  it("clears the active session when its expiry time arrives", () => {
    vi.useFakeTimers()
    const expiresAt = new Date(Date.now() + 1_000).toISOString()
    readStoredOperatorSession.mockReturnValue({
      status: "active",
      token: "op-jwt",
      expiresAt,
    })
    const { queryClient } = renderConsole()

    act(() => vi.advanceTimersByTime(1_001))

    expect(screen.getByText("Your operator session has expired.")).toBeInTheDocument()
    expect(clearStoredOperatorSession).toHaveBeenCalledTimes(1)
    expect(queryClient.getQueryCache().findAll({ queryKey: ["operator"] })).toHaveLength(0)
  })

  it("shows invalid stored session state explicitly", async () => {
    readStoredOperatorSession.mockReturnValue({ status: "invalid" })
    renderConsole()

    expect(await screen.findByText("Your operator session is invalid.")).toBeInTheDocument()
    expect(fetchOperatorSession).not.toHaveBeenCalled()
  })
})
