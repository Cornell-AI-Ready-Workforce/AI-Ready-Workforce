import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactElement } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { push, client } = vi.hoisted(() => ({
  push: vi.fn(),
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorOrganizations: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorOrganizationStaff: vi.fn(),
    createOperatorOrganization: vi.fn(),
    addOperatorOrganizationStaff: vi.fn(),
    enterOperatorPortalView: vi.fn(),
    downloadOperatorCandidateData: vi.fn(),
    createOperatorStaffSetupLink: vi.fn(),
    disableOperatorStaff: vi.fn(),
    fetchOperatorAssignedScenarios: vi.fn(),
    fetchOperatorEmployeeUploads: vi.fn(),
  },
}))
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))

// ops-portal imports these screens on demand. Load them first, or a slow import uses up the first findBy wait.
import "@/components/operator/ops-org-scenario-screens"
import "@/components/operator/ops-organizations-screen"
import { OpsOrganizationScreen, OpsOrganizationsScreen } from "@/components/operator/ops-portal"
import { OperatorApiError } from "@/lib/aiw/operator-client"

const ACME = {
  organization_id: "org-acme",
  slug: "acme",
  name: "Acme",
  allowed_email_domain: "acme.example",
  created_at: "2026-09-30T12:00:00Z",
  staff_count: 2,
  entered_count: null,
  completed_count: null,
  last_activity_at: null,
  status: "available",
  error: null,
  portal_activity_error: null,
}

function page(offset: number, count: number, total: number) {
  return {
    items: Array.from({ length: count }, (_, index) => ({
      ...ACME,
      organization_id: `org-${offset + index + 1}`,
      slug: `org-${offset + index + 1}`,
      name: `Organization ${offset + index + 1}`,
    })),
    total,
    offset,
    limit: 50,
  }
}

function renderScreen(ui: ReactElement) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "operator@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorOrganization.mockResolvedValue(ACME)
  client.fetchOperatorOrganizationStaff.mockResolvedValue({ items: [] })
  client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
  client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [] })
})

describe("OpsOrganizationsScreen", () => {
  it("lists organizations with their org host, scenario count and a dash for counts the API does not report", async () => {
    client.fetchOperatorOrganizations.mockResolvedValue({
      items: [{ ...ACME, assigned_scenario_count: 3 }],
      total: 1,
      offset: 0,
      limit: 100,
    })
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    const row = (await screen.findByRole("link", { name: "Acme" })).closest("tr")!
    expect(within(row).getByText("acme.localhost:3000")).toBeInTheDocument()
    expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Acmeacme.localhost:3000",
      "@acme.example",
      "3",
      "2",
      "—",
      "—",
      "—",
      "Open",
    ])
    expect(screen.getByRole("link", { name: "Acme" })).toHaveAttribute("href", "/operator/organizations/org-acme")
  })

  it("downloads cross-organization raw candidate data with a running state", async () => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizations.mockResolvedValue({ items: [ACME], total: 1, offset: 0, limit: 100 })
    const blob = new Blob([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], { type: "application/zip" })
    let finish: (value: { blob: Blob; filename: string }) => void = () => undefined
    client.downloadOperatorCandidateData.mockReturnValue(new Promise((resolve) => (finish = resolve)))
    const createObjectURL = vi.fn(() => "blob:operator-dataset")
    const revokeObjectURL = vi.fn()
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL }))
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined)
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    const button = await screen.findByRole("button", { name: "Download raw candidate data" })
    await user.click(button)
    expect(button).toBeDisabled()
    finish({ blob, filename: "aiw-candidate-data.zip" })

    await vi.waitFor(() => expect(click).toHaveBeenCalledOnce())
    expect(client.downloadOperatorCandidateData).toHaveBeenCalledWith("op-jwt")
    expect((click.mock.instances[0] as unknown as HTMLAnchorElement).download).toBe("aiw-candidate-data.zip")
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:operator-dataset")
    expect(button).toBeEnabled()
    click.mockRestore()
    vi.unstubAllGlobals()
  })

  it("shows each organization's read failure in its own row", async () => {
    client.fetchOperatorOrganizations.mockResolvedValue({
      items: [
        {
          ...ACME,
          portal_activity_error: { code: "employee_population_unconfigured", detail: "Employee dashboard population is not configured." },
        },
        {
          ...ACME,
          organization_id: "org-north",
          slug: "north",
          name: "Northwind",
          status: "unavailable",
          error: { code: "dedicated_tenant_unavailable", detail: "Dedicated deployments are not reachable from this control plane." },
        },
        { ...ACME, organization_id: "org-helix", slug: "helix", name: "Helix", status: "error", error: { code: "tenant_read_failed", detail: "Tenant read failed." } },
        { ...ACME, organization_id: "org-odd", slug: "odd", name: "Odd", status: "error", error: null },
      ],
      total: 4,
      offset: 0,
      limit: 50,
    })
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    const rowOf = async (name: string) => (await screen.findByRole("link", { name })).closest("tr")!
    const acme = await rowOf("Acme")
    expect(within(acme).getByText("employee_population_unconfigured")).toBeInTheDocument()
    expect(within(acme).getByText("Employee dashboard population is not configured.")).toBeInTheDocument()
    const north = await rowOf("Northwind")
    expect(within(north).getByText("Unavailable")).toBeInTheDocument()
    expect(within(north).getByText("dedicated_tenant_unavailable")).toBeInTheDocument()
    const helix = await rowOf("Helix")
    expect(within(helix).getByText("Read error")).toBeInTheDocument()
    expect(within(helix).getByText("tenant_read_failed")).toBeInTheDocument()
    const odd = await rowOf("Odd")
    expect(within(odd).getByText("operator_response_mismatch")).toBeInTheDocument()
    expect(within(odd).getByText("Operator data is incomplete.")).toBeInTheDocument()
  })

  it("pages through every organization and stops at the last page", async () => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizations.mockImplementation((_token: string, options: { offset: number; limit: number }) =>
      Promise.resolve(page(options.offset, options.offset === 100 ? 20 : 50, 120)),
    )
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    expect(await screen.findByText("Showing 1–50 of 120")).toHaveAttribute("role", "status")
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled()
    expect(client.fetchOperatorOrganizations).toHaveBeenCalledWith("op-jwt", { offset: 0, limit: 50 }, expect.any(AbortSignal))

    await user.click(screen.getByRole("button", { name: "Next" }))
    expect(await screen.findByText("Showing 51–100 of 120")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Next" }))
    expect(await screen.findByText("Showing 101–120 of 120")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Organization 120" })).toBeInTheDocument()
    expect(client.fetchOperatorOrganizations).toHaveBeenCalledWith("op-jwt", { offset: 100, limit: 50 }, expect.any(AbortSignal))
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
  })

  it("keeps the previous page on screen while the next one loads", async () => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizations.mockImplementation((_token: string, options: { offset: number; limit: number }) =>
      options.offset === 0 ? Promise.resolve(page(0, 50, 100)) : new Promise(() => undefined),
    )
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Next" }))

    expect(await screen.findByText("Refreshing…")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Organization 1" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
  })

  it("shows the running state when a cached page refetches", async () => {
    const user = userEvent.setup()
    let firstPageCalls = 0
    client.fetchOperatorOrganizations.mockImplementation((_token: string, options: { offset: number; limit: number }) => {
      if (options.offset > 0) return Promise.resolve(page(options.offset, 50, 100))
      firstPageCalls += 1
      return firstPageCalls === 1 ? Promise.resolve(page(0, 50, 100)) : new Promise(() => undefined)
    })
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Next" }))
    expect(await screen.findByText("Showing 51–100 of 100")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Previous" }))

    expect(await screen.findByText("Showing 1–50 of 100")).toBeInTheDocument()
    expect(screen.getByText("Refreshing…")).toBeInTheDocument()
  })

  it("returns to the last page that has rows when the list shrinks under the current page", async () => {
    const user = userEvent.setup()
    let total = 120
    client.fetchOperatorOrganizations.mockImplementation((_token: string, options: { offset: number; limit: number }) =>
      Promise.resolve(page(options.offset, Math.max(0, Math.min(50, total - options.offset)), total)),
    )
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <OpsOrganizationsScreen orgHostBase="localhost:3000" />
      </QueryClientProvider>,
    )

    await user.click(await screen.findByRole("button", { name: "Next" }))
    await user.click(await screen.findByRole("button", { name: "Next" }))
    expect(await screen.findByText("Showing 101–120 of 120")).toBeInTheDocument()
    total = 100
    await act(() => queryClient.invalidateQueries())

    expect(await screen.findByText("Showing 51–100 of 100")).toBeInTheDocument()
    expect(screen.queryByText(/Showing 0/)).toBeNull()
    expect(client.fetchOperatorOrganizations).toHaveBeenLastCalledWith("op-jwt", { offset: 50, limit: 50 }, expect.any(AbortSignal))
  })

  it("shows an identity failure instead of the organizations", async () => {
    client.fetchOperatorSession.mockRejectedValue(new OperatorApiError("Operator API is unavailable", 503, "unavailable"))
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    expect(await screen.findByText("Couldn't load operator identity")).toBeInTheDocument()
    expect(client.fetchOperatorOrganizations).not.toHaveBeenCalled()
  })

  it("waits for the operator identity before loading organizations", async () => {
    client.fetchOperatorSession.mockReturnValue(new Promise(() => undefined))
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    expect(await screen.findByLabelText("Loading operator identity")).toBeInTheDocument()
    expect(client.fetchOperatorOrganizations).not.toHaveBeenCalled()
  })

  it("marks a taken slug on the slug field and opens the new organization after creating it", async () => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizations.mockResolvedValue({ items: [], total: 0, offset: 0, limit: 100 })
    renderScreen(<OpsOrganizationsScreen orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Create organization" }))
    const dialog = await screen.findByRole("dialog")
    await user.type(within(dialog).getByLabelText("Name"), "Acme Freight")
    await user.type(within(dialog).getByLabelText("Allowed email domain"), "acme.com")

    client.createOperatorOrganization.mockRejectedValueOnce(new OperatorApiError("Organization slug already exists", 409, "conflict"))
    await user.click(within(dialog).getByRole("button", { name: "Create organization" }))
    expect(await within(dialog).findByText("This slug is taken.")).toBeInTheDocument()
    expect(client.createOperatorOrganization).toHaveBeenCalledWith("op-jwt", {
      name: "Acme Freight",
      slug: "acme-freight",
      allowed_email_domain: "acme.com",
    })

    client.createOperatorOrganization.mockResolvedValueOnce({ organization_id: "org-acme" })
    await user.click(within(dialog).getByRole("button", { name: "Create organization" }))
    await vi.waitFor(() => expect(push).toHaveBeenCalledWith("/operator/organizations/org-acme"))
    // Activity keeps the page mounted after navigation, so nothing may stay pending.
    await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  })
})

describe("OpsOrganizationScreen", () => {
  it("adds staff with the API role value and shows the setup link from the response", async () => {
    const user = userEvent.setup()
    client.addOperatorOrganizationStaff.mockResolvedValue({
      membership_id: "m3",
      email: "sam.ortiz@acme.example",
      setup_url: "https://acme.example/setup/tok",
      expires_at: "2026-10-07T14:20:00Z",
    })
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Add staff" }))
    await user.type(screen.getByLabelText("Work email"), "sam.ortiz@acme.example")
    await user.click(screen.getByRole("button", { name: "Create setup link" }))

    expect(await screen.findByLabelText("Setup link")).toHaveValue("https://acme.example/setup/tok")
    expect(client.addOperatorOrganizationStaff).toHaveBeenCalledWith("op-jwt", "org-acme", {
      email: "sam.ortiz@acme.example",
      role: "org_staff",
    })
    expect(client.fetchOperatorOrganizationStaff).toHaveBeenCalledTimes(2)
  })

  it.each([
    ["email_domain_mismatch", 422, "Use an @acme.example address."],
    ["staff_exists", 409, "This person already has an account."],
  ] as const)("shows the server's %s rejection on the email field", async (code, status, message) => {
    const user = userEvent.setup()
    client.addOperatorOrganizationStaff.mockRejectedValue(new OperatorApiError("Rejected", status, code))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Add staff" }))
    // The client check passes; the server still has the final say.
    await user.type(screen.getByLabelText("Work email"), "sam@acme.example")
    await user.click(screen.getByRole("button", { name: "Create setup link" }))

    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(client.addOperatorOrganizationStaff).toHaveBeenCalled()
  })

  it("stops showing a member's setup link once that member is disabled", async () => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizationStaff.mockResolvedValue({
      items: [{ membership_id: "m1", email: "priya.raman@acme.example", role: "org_staff", status: "pending", last_signed_in_at: null }],
    })
    client.createOperatorStaffSetupLink.mockResolvedValue({
      email: "priya.raman@acme.example",
      setup_url: "https://acme.example/setup/new",
      expires_at: "2026-10-07T14:20:00Z",
    })
    client.disableOperatorStaff.mockResolvedValue(undefined)
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "New setup link" }))
    expect(await screen.findByLabelText("Setup link")).toHaveValue("https://acme.example/setup/new")
    await user.click(screen.getByRole("button", { name: "Disable" }))

    await vi.waitFor(() => expect(screen.queryByLabelText("Setup link")).toBeNull())
    expect(client.disableOperatorStaff).toHaveBeenCalledWith("op-jwt", "org-acme", "m1")
  })

  it.each([
    ["cannot_disable_self", "You can't disable your own account."],
  ])("explains a %s disable rejection", async (code, message) => {
    const user = userEvent.setup()
    client.fetchOperatorOrganizationStaff.mockResolvedValue({
      items: [{ membership_id: "m1", email: "dana.whitfield@acme.example", role: "org_admin", status: "active", last_signed_in_at: null }],
    })
    client.disableOperatorStaff.mockRejectedValue(new OperatorApiError("Rejected", 409, code))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Disable" }))

    expect(await screen.findByText(message)).toBeInTheDocument()
  })

  it("links Research data to the legacy research page", async () => {
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    expect(await screen.findByRole("link", { name: "Research data" })).toHaveAttribute(
      "href",
      "/operator/organizations/org-acme/research",
    )
  })

  it("enters the read-only view through the API", async () => {
    const user = userEvent.setup()
    client.enterOperatorPortalView.mockResolvedValue({ organization_id: "org-acme" })
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    expect(await screen.findByText("acme.localhost:3000")).toBeInTheDocument()
    await user.click(screen.getByRole("button", { name: "Enter org" }))

    expect(client.enterOperatorPortalView).toHaveBeenCalledWith("op-jwt", "org-acme")
    expect(push).toHaveBeenCalledWith("/operator/organizations/org-acme/view/dashboard")
    // Activity keeps the page mounted after navigation, so nothing may stay pending.
    await waitFor(() => expect(screen.getByRole("button", { name: "Enter org" })).toBeEnabled())
  })
})
