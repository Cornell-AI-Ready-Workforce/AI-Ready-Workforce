// The retire tests, split from ops-scenarios.test.tsx to keep that file at its
// size baseline. The setup below repeats that file's setup on purpose: its
// helpers are private to it.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import type { ReactElement } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { client } = vi.hoisted(() => ({
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorOrganizationStaff: vi.fn(),
    fetchOperatorOrganizations: vi.fn(),
    fetchOperatorScenarios: vi.fn(),
    fetchOperatorScenario: vi.fn(),
    fetchOperatorScenarioOptions: vi.fn(),
    fetchOperatorAssignedScenarios: vi.fn(),
    fetchOperatorEmployeeUploads: vi.fn(),
  },
}))
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))

import { OpsScenarioScreen, OpsScenariosScreen } from "@/components/operator/ops-portal"
import type { ScenarioRead } from "@/lib/aiw/types"

const ACME = {
  organization_id: "org-acme",
  slug: "acme",
  name: "Acme",
  allowed_email_domain: "acme.example",
  created_at: "2026-09-30T12:00:00Z",
  status: "available",
  error: null,
}

function scenario(overrides: Partial<ScenarioRead> = {}): ScenarioRead {
  return {
    id: "fam-smoke",
    slug: "generator-smoke",
    name: "Generator end-to-end smoke assessment",
    status: "published",
    availability: "all",
    organization_id: null,
    registered: true,
    already_assigned: false,
    task_count: 1,
    time_limits_minutes: [30],
    total_minutes: 30,
    tasks: [{ key: "t1", name: "Task 1", time_limit_minutes: 30, dimensions: ["delegation"], label_only_dimensions: [] }],
    organizations: [],
    ...overrides,
  }
}

function renderScreen(ui: ReactElement) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={queryClient}>{ui}</QueryClientProvider>)
}

const fetchMock = vi.fn<(input: string, init?: RequestInit) => Promise<Response>>()
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
const header = (init: RequestInit | undefined, name: string) => new Headers(init?.headers).get(name)

beforeEach(() => {
  vi.clearAllMocks()
  vi.stubGlobal("fetch", fetchMock)
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "ops@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorOrganization.mockResolvedValue(ACME)
  client.fetchOperatorOrganizationStaff.mockResolvedValue({ items: [] })
  client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
  client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [] })
  client.fetchOperatorOrganizations.mockResolvedValue({ items: [ACME], total: 1, offset: 0, limit: 100 })
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("retire", () => {
  it("shows a retired scenario as Retired in the library", async () => {
    client.fetchOperatorScenarios.mockResolvedValue({ items: [scenario({ status: "retired" })] })
    renderScreen(<OpsScenariosScreen />)

    const row = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    expect(within(row).getAllByRole("cell")[4]).toHaveTextContent("Retired")
  })

  it("asks to confirm Retire and retires nothing on Cancel", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Retire" }))
    const dialog = await screen.findByRole("dialog", { name: "Retire scenario" })
    expect(within(dialog).getByRole("button", { name: "Retire" })).toBeEnabled()
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }))

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.getByRole("button", { name: "Retire" })).toBeEnabled()
  })

  it("retires a published scenario on confirm with a running state, then shows it Retired without Retire", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Retire" }))
    expect(fetchMock).not.toHaveBeenCalled()
    const dialog = await screen.findByRole("dialog", { name: "Retire scenario" })
    await user.click(within(dialog).getByRole("button", { name: "Retire" }))
    expect(within(dialog).getByRole("button", { name: "Retire" })).toHaveAttribute("aria-busy", "true")
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled()
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/operator/scenarios/fam-smoke/retire")
    expect(init?.method).toBe("POST")
    expect(header(init, "Authorization")).toBe("Bearer op-jwt")

    client.fetchOperatorScenario.mockResolvedValue(scenario({ status: "retired" }))
    finish(json(scenario({ status: "retired" })))
    await waitFor(() => expect(screen.queryByRole("button", { name: "Retire" })).toBeNull())
    expect(screen.queryByRole("dialog")).toBeNull()
    expect(screen.getByText("Status").nextElementSibling).toHaveTextContent("Retired")
  })

  it("keeps the confirm open and names the failure when the scenario is no longer published", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    fetchMock.mockResolvedValueOnce(json({ code: "scenario_not_published", detail: "Only a published scenario can be retired." }, 409))
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Retire" }))
    const dialog = await screen.findByRole("dialog", { name: "Retire scenario" })
    await user.click(within(dialog).getByRole("button", { name: "Retire" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Only a published scenario can be retired.")
    expect(within(dialog).getByRole("button", { name: "Retire" })).toBeEnabled()
  })

  it("offers no Retire for a draft", async () => {
    client.fetchOperatorScenario.mockResolvedValue(scenario({ status: "draft" }))
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    expect(await screen.findByRole("button", { name: "Preview as employee" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Retire" })).toBeNull()
  })
})
