import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { push, client } = vi.hoisted(() => ({
  push: vi.fn(),
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorPortalViewStaff: vi.fn(),
    fetchOperatorPortalViewDashboard: vi.fn(),
    exitOperatorPortalView: vi.fn(),
  },
}))
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))

import { OperatorPortalView, type OperatorPortalPage } from "@/components/operator/operator-portal-view"
import { OperatorApiError } from "@/lib/aiw/operator-client"

function renderView(page: OperatorPortalPage) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <OperatorPortalView organizationId="org-acme" page={page} />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorOrganization.mockResolvedValue({ organization_id: "org-acme", slug: "acme", name: "Acme" })
  client.fetchOperatorSession.mockResolvedValue({ subject: "operator@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorPortalViewStaff.mockResolvedValue({
    items: [
      { membership_id: "m1", email: "dana.whitfield@acme.example", role: "org_admin", status: "active", last_signed_in_at: "2026-09-30T12:00:00Z" },
      { membership_id: "m2", email: "priya.raman@acme.example", role: "org_staff", status: "pending", last_signed_in_at: null },
    ],
  })
})

describe("OperatorPortalView", () => {
  it("shows the team read only: banner, no row actions, no add form", async () => {
    renderView("team")

    expect(await screen.findByText("dana.whitfield@acme.example")).toBeInTheDocument()
    expect(screen.getByRole("status", { name: "" })).toHaveTextContent("Operator view")
    expect(screen.getByRole("status", { name: "" })).toHaveTextContent("Acme · Read only")
    expect(screen.getByRole("button", { name: /Add teammate/ })).toBeDisabled()
    for (const row of screen.getAllByRole("row").slice(1)) {
      expect(within(row).queryByRole("button")).toBeNull()
    }
    expect(screen.queryByLabelText("Work email")).toBeNull()
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull()
    expect(client.fetchOperatorPortalViewStaff).toHaveBeenCalledWith("op-jwt", "org-acme", expect.any(AbortSignal))
  })

  it("shows an explicit error instead of a dashboard when the API answers 503", async () => {
    client.fetchOperatorPortalViewDashboard.mockRejectedValue(new OperatorApiError("Portal API is unavailable", 503, "unavailable"))
    renderView("dashboard")

    expect(await screen.findByText("Dashboard unavailable")).toBeInTheDocument()
    expect(
      screen.getByText("Dashboard data is not available. Try again later, or contact the platform operator."),
    ).toBeInTheDocument()
    expect(screen.queryByText("Completed")).toBeNull()
    // No group until the viewer picks one, so the API default applies.
    expect(client.fetchOperatorPortalViewDashboard).toHaveBeenCalledWith("op-jwt", "org-acme", { range: 30 }, expect.any(AbortSignal))
  })

  it("shows an identity failure instead of the read-only view", async () => {
    client.fetchOperatorSession.mockRejectedValue(new OperatorApiError("Operator API is unavailable", 503, "unavailable"))
    renderView("team")

    expect(await screen.findByText("Couldn't load operator identity")).toBeInTheDocument()
    expect(screen.queryByText("dana.whitfield@acme.example")).toBeNull()
  })

  it("exits through the API before returning to the organization", async () => {
    const user = userEvent.setup()
    client.exitOperatorPortalView.mockResolvedValue(undefined)
    renderView("team")

    await user.click(await screen.findByRole("button", { name: "Exit" }))

    expect(client.exitOperatorPortalView).toHaveBeenCalledWith("op-jwt", "org-acme")
    // The navigation transition runs after the exit request resolves, outside the click's
    // act scope, so wait for it instead of racing the scheduler.
    await waitFor(() => expect(push).toHaveBeenCalledWith("/operator/organizations/org-acme"))
    // Activity keeps the page mounted after navigation, so nothing may stay pending.
    await waitFor(() => expect(screen.getByRole("button", { name: "Exit" })).toBeEnabled())
  })
})
