import { beforeEach, describe, expect, it, vi } from "vitest"
import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { OperatorDashboard } from "@/components/operator/operator-dashboard"
import { OperatorApiError } from "@/lib/aiw/operator-client"
import type { OperatorTenantFanoutResponse } from "@/lib/aiw/types"

const {
  fetchOperatorSession,
  fetchOperatorOrganization,
  fetchOperatorOrganizationActivity,
  fetchOperatorAssessmentRuns,
} = vi.hoisted(() => ({
  fetchOperatorSession: vi.fn(),
  fetchOperatorOrganization: vi.fn(),
  fetchOperatorOrganizationActivity: vi.fn(),
  fetchOperatorAssessmentRuns: vi.fn(),
}))

vi.mock("@/lib/aiw/operator-client", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/aiw/operator-client")>()
  return {
    ...actual,
    fetchOperatorSession,
      fetchOperatorOrganization,
    fetchOperatorOrganizationActivity,
    fetchOperatorAssessmentRuns,
  }
})

vi.mock("@/components/brand-mark", () => ({
  BrandMark: () => <span data-testid="brand-mark" />,
}))

const SESSION = { subject: "operator@cornell.edu", actor_type: "platform_operator" }
const EXPIRES_AT = new Date(Date.now() + 60_000).toISOString()

const THREE_STATUSES: OperatorTenantFanoutResponse = {
  items: [
    {
      organization_id: "org_ilr",
      slug: "cornell-ilr",
      name: "Cornell ILR Pilot",
      kind: "customer",
      isolation_tier: "shared",
      status: "available",
      health: { status: "ok", latency_ms: 12, detail: {} },
      usage: { window_days: 30, sessions: 16, emails_sent: 40, reports_available: 9 },
      error: null,
    },
    {
      organization_id: "org_northwind",
      slug: "northwind",
      name: "Northwind Group",
      kind: "customer",
      isolation_tier: "dedicated",
      status: "unavailable",
      health: null,
      usage: null,
      error: {
        code: "dedicated_tenant_unavailable",
        detail: "Dedicated deployments are not reachable from this control plane.",
      },
    },
    {
      organization_id: "org_helix",
      slug: "helix",
      name: "Helix Foods",
      kind: "demo",
      isolation_tier: "shared",
      status: "error",
      health: null,
      usage: null,
      error: { code: "tenant_read_failed", detail: "Tenant operational data is unavailable." },
    },
  ],
  total: 3,
  offset: 0,
  limit: 50,
}

function renderDashboard(overrides: {
  token?: string
  onSignOut?: () => void
  onSessionExpired?: () => void
  organizationId?: string
} = {}) {
  return render(
    <OperatorDashboard
      token={overrides.token ?? "op-jwt"}
      expiresAt={EXPIRES_AT}
      organizationId={overrides.organizationId ?? "org_ilr"}
      onSignOut={overrides.onSignOut ?? vi.fn()}
      onSessionExpired={overrides.onSessionExpired ?? vi.fn()}
    />,
  )
}

describe("OperatorDashboard", () => {
  beforeEach(() => {
    fetchOperatorSession.mockReset()
    fetchOperatorOrganization.mockReset()
    fetchOperatorOrganizationActivity.mockReset()
    fetchOperatorAssessmentRuns.mockReset()
    fetchOperatorAssessmentRuns.mockResolvedValue({ items: [] })
    fetchOperatorSession.mockResolvedValue(SESSION)
    fetchOperatorOrganization.mockResolvedValue(THREE_STATUSES.items[0])
    fetchOperatorOrganizationActivity.mockResolvedValue({
      organization_id: "org_ilr",
      status: "available",
      activity: null,
      error: null,
    })
  })

  it("renders organization health, usage, and recent activity inside the operator shell", async () => {
    fetchOperatorOrganization.mockResolvedValue(THREE_STATUSES.items[0])
    fetchOperatorOrganizationActivity.mockResolvedValue({
      organization_id: "org_ilr",
      status: "available",
      activity: {
        active_cases: 3,
        awaiting_review: 2,
        in_flight_jobs: 1,
        scored_session_count: 4,
        recent_sessions: [
          {
            id: "11111111-2222-4333-8444-555555555555",
            status: "submitted",
            review_status: "awaiting_review",
            last_scored_at: null,
            created_at: "2026-08-12T00:00:00Z",
          },
        ],
      },
      error: null,
    })

    renderDashboard({ organizationId: "org_ilr" })

    expect(await screen.findByRole("heading", { name: "Cornell ILR Pilot" })).toBeInTheDocument()
    expect(screen.getByTestId("brand-mark")).toBeInTheDocument()
    expect(screen.getByText("AI-Ready Workforce")).toBeInTheDocument()
    expect(screen.getByText("Operations")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Organizations" })).toHaveAttribute(
      "aria-current",
      "page",
    )
    expect(screen.getByRole("heading", { name: "Queue health" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "30-day usage" })).toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "Recent sessions" })).toBeInTheDocument()
    expect(await screen.findByText("11111111")).toBeInTheDocument()
    expect(fetchOperatorOrganization).toHaveBeenCalledWith("op-jwt", "org_ilr", expect.any(AbortSignal))
    expect(fetchOperatorOrganizationActivity).toHaveBeenCalledWith("op-jwt", "org_ilr", expect.any(AbortSignal))
  })

  it("keeps assessment-run exports available when dedicated operations are unavailable", async () => {
    fetchOperatorOrganization.mockResolvedValue(THREE_STATUSES.items[1])
    fetchOperatorAssessmentRuns.mockResolvedValue({
      items: [
        {
          id: "11111111-2222-4333-8444-555555555555",
          title: "Internal QA run",
          status: "closed",
          created_at: "2026-08-29T00:00:00Z",
          updated_at: "2026-08-29T01:00:00Z",
        },
      ],
    })

    renderDashboard({ organizationId: "org_northwind" })

    expect(await screen.findByRole("heading", { name: "Assessment runs" })).toBeInTheDocument()
    expect(screen.getByText("Internal QA run")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Raw export" })).toBeEnabled()
    expect(screen.getByRole("button", { name: "Derived export" })).toBeEnabled()
    expect(fetchOperatorAssessmentRuns).toHaveBeenCalledWith("op-jwt", "org_northwind", expect.any(AbortSignal))
    expect(fetchOperatorOrganizationActivity).not.toHaveBeenCalled()
  })

  it("renders a sanitized missing-organization state inside the operator shell", async () => {
    fetchOperatorOrganization.mockRejectedValue(
      new OperatorApiError(
        "Organization not found.",
        404,
        "operator_organization_not_found",
      ),
    )

    renderDashboard({ organizationId: "org_missing_secret" })

    expect(await screen.findByText("Organization not found.")).toBeInTheDocument()
    expect(screen.getByText("AI-Ready Workforce")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Organizations" })).toBeInTheDocument()
    expect(screen.queryByText("org_missing_secret")).not.toBeInTheDocument()
    expect(fetchOperatorOrganizationActivity).not.toHaveBeenCalled()
  })

  it("renders an explicit organization loading state", async () => {
    fetchOperatorOrganization.mockReturnValue(new Promise(() => undefined))

    renderDashboard({ organizationId: "org_ilr" })

    expect(await screen.findByRole("status", { name: "Loading organization…" })).toBeInTheDocument()
  })

  it("renders an explicit organization failure with retry", async () => {
    fetchOperatorOrganization.mockRejectedValue(
      new OperatorApiError(
        "Operator API is unavailable.",
        502,
        "operator_upstream_unreachable",
      ),
    )

    renderDashboard({ organizationId: "org_ilr" })

    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText("Could not load organization.")).toBeInTheDocument()
    expect(within(alert).getByText("Operator API is unavailable.")).toBeInTheDocument()
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })

  it("keeps organization detail visible when recent activity fails", async () => {
    fetchOperatorOrganization.mockResolvedValue(THREE_STATUSES.items[0])
    fetchOperatorOrganizationActivity.mockRejectedValue(
      new OperatorApiError(
        "Operator API is unavailable.",
        502,
        "operator_upstream_unreachable",
      ),
    )

    renderDashboard({ organizationId: "org_ilr" })

    expect(await screen.findByRole("heading", { name: "Cornell ILR Pilot" })).toBeInTheDocument()
    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText("Could not load recent sessions.")).toBeInTheDocument()
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument()
  })

  it("ends the session immediately when the session read returns 401", async () => {
    fetchOperatorSession.mockRejectedValue(
      new OperatorApiError("Operator session expired.", 401, "operator_session_expired"),
    )
    const onSessionExpired = vi.fn()
    renderDashboard({ token: "stale", onSessionExpired })

    await waitFor(() => expect(onSessionExpired).toHaveBeenCalledTimes(1))
  })

  it("shows an explicit identity failure and does not load the organization", async () => {
    fetchOperatorSession.mockRejectedValue(
      new OperatorApiError(
        "Operator API is unavailable.",
        502,
        "operator_upstream_unreachable",
      ),
    )
    renderDashboard()

    const alert = await screen.findByRole("alert")
    expect(within(alert).getByText("Could not load operator identity.")).toBeInTheDocument()
    expect(within(alert).getByText("Operator API is unavailable.")).toBeInTheDocument()
    expect(within(alert).getByRole("button", { name: "Retry" })).toBeInTheDocument()
    expect(within(alert).getByRole("button", { name: "Sign out" })).toBeInTheDocument()
    expect(fetchOperatorOrganization).not.toHaveBeenCalled()
    expect(screen.queryByLabelText("Loading operator identity")).not.toBeInTheDocument()
  })

  it("shows the operator identity and signs out from the topbar control", async () => {
    const onSignOut = vi.fn()
    renderDashboard({ onSignOut })

    expect(await screen.findByText("operator@cornell.edu")).toBeInTheDocument()
    expect(screen.getByText("Platform operator")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }))
    expect(onSignOut).toHaveBeenCalledTimes(1)
  })
})
