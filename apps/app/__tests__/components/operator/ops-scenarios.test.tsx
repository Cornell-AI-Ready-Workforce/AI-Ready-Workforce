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

import { OpsOrganizationScreen, OpsScenarioScreen, OpsScenariosScreen } from "@/components/operator/ops-portal"
import { OperatorApiError } from "@/lib/aiw/operator-client"
import { ASSIGNED } from "@/__tests__/fixtures/assigned-scenario"
import type { EmployeeUploadBatch, ScenarioRead } from "@/lib/aiw/types"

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



const BATCH: EmployeeUploadBatch = {
  id: "batch-1",
  file_name: "acme-new-hires.csv",
  scenario_id: "fam-smoke",
  scenario_name: "Generator end-to-end smoke assessment",
  run_id: "run-1",
  created_at: "2026-09-30T12:00:00Z",
  uploaded_by: "ops@cornell.edu",
  links_issued: 2,
  skipped_duplicate_count: 1,
  skipped_other_domain_count: 2,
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

describe("scenario library", () => {
  it("lists each scenario with its Scenario ID, length, status, availability and organizations", async () => {
    client.fetchOperatorScenarios.mockResolvedValue({
      items: [
        scenario({ organizations: [{ organization_id: "org-acme", name: "Acme", slug: "acme", links_issued: 2 }] }),
        scenario({
          id: "fam-linehaul",
          slug: "acme-linehaul-dispatch",
          name: "Acme Linehaul Dispatch Handoff",
          status: "draft",
          availability: "restricted",
          organization_id: "org-acme",
          organization_name: "Acme",
          organization_slug: "acme",
          task_count: 2,
          time_limits_minutes: [30, 30],
          total_minutes: 60,
        }),
      ],
    })
    renderScreen(<OpsScenariosScreen />)

    const smoke = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    expect(within(smoke).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Generator end-to-end smoke assessmentgenerator-smoke",
      "1",
      "30 min",
      "4D · Quality",
      "Published?",
      "All organizations",
      "Acme",
      "Open",
    ])
    expect(smoke.querySelector("a")).toHaveAttribute("href", "/operator/scenarios/fam-smoke")
    const linehaul = screen.getByRole("link", { name: "Acme Linehaul Dispatch Handoff" }).closest("tr")!
    expect(within(linehaul).getByText("Acme", { selector: "td" })).toBeInTheDocument()
    expect(within(linehaul).getByText("Draft")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Scenarios" })).toHaveAttribute("aria-current", "page")
  })

  it("shows the actionable message when no library organization exists", async () => {
    client.fetchOperatorScenarios.mockRejectedValue(
      new OperatorApiError(
        "Scenario library is not configured. Run make create-scenario-library first.",
        409,
        "scenario_library_unconfigured",
      ),
    )
    renderScreen(<OpsScenariosScreen />)

    expect(await screen.findByText("Couldn't load scenarios")).toBeInTheDocument()
    expect(screen.getByText("Scenario library not set up. Run make create-scenario-library.")).toBeInTheDocument()
  })

  it("shows a scenario's registration in the side panel and each organization using it with its org host", async () => {
    client.fetchOperatorScenario.mockResolvedValue(
      scenario({ organizations: [{ organization_id: "org-acme", name: "Acme", slug: "acme", links_issued: 248 }] }),
    )
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="app.aiw.localhost:3024" />)

    expect(await screen.findByRole("heading", { name: "Generator end-to-end smoke assessment" })).toBeInTheDocument()
    const panel = screen.getByRole("complementary", { name: "Availability" })
    expect(within(panel).getByLabelText("Scenario ID")).toHaveValue("generator-smoke")
    expect(within(panel).getByRole("radio", { name: "All organizations" })).toHaveAttribute("aria-checked", "true")
    expect(within(panel).getByRole("button", { name: "Save" })).toBeEnabled()
    // Publishing stays the make publish-family step; the panel has no Publish control.
    expect(within(panel).queryByRole("button", { name: "Publish" })).toBeNull()
    expect(within(panel).queryByRole("button", { name: /^Open decision: / })).toBeNull()
    const row = screen.getByRole("link", { name: "Acme" }).closest("tr")!
    expect(within(row).getByText("acme.app.aiw.localhost:3024")).toBeInTheDocument()
    expect(within(row).getByText("248")).toBeInTheDocument()
  })
})

describe("scenario registration", () => {
  const UNREGISTERED = scenario({
    id: "fam-vendor",
    slug: null,
    name: "Vendor review",
    status: "draft",
    availability: null,
    registered: false,
  })

  it("marks an unregistered scenario Not registered beside its publish state", async () => {
    client.fetchOperatorScenarios.mockResolvedValue({ items: [UNREGISTERED] })
    renderScreen(<OpsScenariosScreen />)

    const row = (await screen.findByRole("link", { name: "Vendor review" })).closest("tr")!
    expect(within(row).getAllByRole("cell")[4]).toHaveTextContent("DraftNot registered")
  })

  it("registers a scenario for one organization and refreshes it", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenario.mockResolvedValue(UNREGISTERED)
    renderScreen(<OpsScenarioScreen scenarioId="fam-vendor" orgHostBase="localhost:3000" />)

    const panel = await screen.findByRole("complementary", { name: "Availability" })
    await user.type(within(panel).getByLabelText("Scenario ID"), "Vendor Review")
    await user.click(within(panel).getByRole("button", { name: "Register" }))
    expect(within(panel).getByRole("alert")).toHaveTextContent("Use lowercase letters, numbers and single hyphens.")
    expect(fetchMock).not.toHaveBeenCalled()

    await user.clear(within(panel).getByLabelText("Scenario ID"))
    await user.type(within(panel).getByLabelText("Scenario ID"), "vendor-review")
    await user.click(within(panel).getByRole("radio", { name: "One organization" }))
    await user.click(within(panel).getByRole("button", { name: "Register" }))
    expect(within(panel).getByRole("alert")).toHaveTextContent("Select an organization.")

    await user.click(within(panel).getByRole("combobox", { name: "Organization" }))
    await user.click(await screen.findByRole("option", { name: "Acme" }))
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    await user.click(within(panel).getByRole("button", { name: "Register" }))

    expect(within(panel).getByRole("button", { name: "Register" })).toHaveAttribute("aria-busy", "true")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/operator/scenarios/fam-vendor/registration")
    expect(init?.method).toBe("PUT")
    expect(header(init, "Authorization")).toBe("Bearer op-jwt")
    expect(JSON.parse(String(init?.body))).toEqual({
      slug: "vendor-review",
      availability: "restricted",
      organization_id: "org-acme",
    })
    const registered = { ...UNREGISTERED, slug: "vendor-review", availability: "restricted" as const, organization_id: "org-acme", registered: true }
    client.fetchOperatorScenario.mockResolvedValue(registered)
    finish(json(registered))
    expect(await screen.findByRole("button", { name: "Save" })).toBeEnabled()
    expect(screen.getByRole("radio", { name: "One organization" })).toHaveAttribute("aria-checked", "true")
  })

  it("explains a Scenario ID that another scenario already uses", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenario.mockResolvedValue(UNREGISTERED)
    fetchMock.mockResolvedValueOnce(json({ code: "scenario_slug_taken", detail: "Scenario slug already registered." }, 409))
    renderScreen(<OpsScenarioScreen scenarioId="fam-vendor" orgHostBase="localhost:3000" />)

    const panel = await screen.findByRole("complementary", { name: "Availability" })
    await user.type(within(panel).getByLabelText("Scenario ID"), "generator-smoke")
    await user.click(within(panel).getByRole("button", { name: "Register" }))

    expect(await within(panel).findByRole("alert")).toHaveTextContent("Another scenario uses this Scenario ID.")
    expect(within(panel).getByRole("button", { name: "Register" })).toBeEnabled()
  })
})

describe("preview as employee", () => {
  function fakeTab() {
    return { opener: {} as unknown, location: { href: "" }, close: vi.fn() }
  }

  it("opens a tab inside the click and sends it to the preview session's start page", async () => {
    const user = userEvent.setup()
    const tab = fakeTab()
    const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window)
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Preview as employee" }))
    expect(open).toHaveBeenCalledWith("", "_blank")
    expect(tab.opener).toBeNull()
    expect(screen.getByRole("button", { name: "Preview as employee" })).toHaveAttribute("aria-busy", "true")
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/operator/scenarios/fam-smoke/preview")
    expect(init?.method).toBe("POST")
    expect(header(init, "Authorization")).toBe("Bearer op-jwt")

    finish(json({ session_start_url: "/session/sess-1/start" }))
    await waitFor(() => expect(tab.location.href).toBe(new URL("/session/sess-1/start", window.location.origin).toString()))
    expect(screen.getByRole("button", { name: "Preview as employee" })).not.toHaveAttribute("aria-busy")
    open.mockRestore()
  })

  it("closes the tab and names the failure when the preview cannot start", async () => {
    const user = userEvent.setup()
    const tab = fakeTab()
    const open = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window)
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    fetchMock.mockResolvedValueOnce(json({ code: "conflict", detail: "Request conflicts with current state" }, 409))
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Preview as employee" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Request conflicts with current state")
    expect(tab.close).toHaveBeenCalledTimes(1)
    expect(tab.location.href).toBe("")
    open.mockRestore()
  })

  it("asks for pop-ups when the browser blocks the tab, without starting a session", async () => {
    const user = userEvent.setup()
    const open = vi.spyOn(window, "open").mockReturnValue(null)
    client.fetchOperatorScenario.mockResolvedValue(scenario())
    renderScreen(<OpsScenarioScreen scenarioId="fam-smoke" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Preview as employee" }))
    expect(screen.getByRole("alert")).toHaveTextContent("Allow pop-ups for this site to open the preview.")
    expect(fetchMock).not.toHaveBeenCalled()
    open.mockRestore()
  })
})

describe("org detail scenarios and employees", () => {
  it("adds a scenario from the picker, where drafts and assigned scenarios cannot be picked", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    client.fetchOperatorScenarioOptions.mockResolvedValue({
      items: [
        scenario({ already_assigned: true }),
        scenario({ id: "fam-draft", slug: "campaign-email-builder", name: "Segment the campaign", status: "draft" }),
        scenario({ id: "fam-rd", slug: "ai-fluency-recovery-day", name: "Recovery Day", task_count: 2, total_minutes: 60 }),
      ],
    })
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Add scenario" }))
    const dialog = await screen.findByRole("dialog")
    expect(await within(dialog).findByRole("radio", { name: /Generator end-to-end/ })).toHaveAttribute("aria-disabled", "true")
    expect(within(dialog).getByRole("radio", { name: /Segment the campaign/ })).toHaveAttribute("aria-disabled", "true")
    expect(client.fetchOperatorScenarioOptions).toHaveBeenCalledWith("op-jwt", "org-acme", expect.any(AbortSignal))

    fetchMock.mockResolvedValueOnce(
      json({ code: "scenario_publication_invalid", detail: "Scenario publication checks failed." }, 409),
    )
    await user.click(within(dialog).getByRole("radio", { name: /Recovery Day/ }))
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This scenario failed its publish checks.")

    fetchMock.mockResolvedValueOnce(json({ ...ASSIGNED, scenario_id: "fam-rd" }, 201))
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())

    const [first, second] = fetchMock.mock.calls
    expect(first[0]).toBe("/api/operator/organizations/org-acme/scenarios")
    expect(first[1]?.method).toBe("POST")
    expect(JSON.parse(String(first[1]?.body))).toEqual({
      scenario_id: "fam-rd",
      condition_assignment: "fixed",
      feedback_condition: "ai_feedback",
    })
    expect(header(first[1], "Authorization")).toBe("Bearer op-jwt")
    // A retry of the same attempt reuses its key, so the backend cannot copy the scenario twice.
    expect(header(first[1], "Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/)
    expect(header(second[1], "Idempotency-Key")).toBe(header(first[1], "Idempotency-Key"))
    await waitFor(() => expect(client.fetchOperatorAssignedScenarios).toHaveBeenCalledTimes(2))
  })

  it("removes an assigned scenario with a running state on that row", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    const row = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "Generator end-to-end smoke assessment",
      "Fixed · AI feedback",
      "1",
      "30 min",
      "0",
      "Remove",
    ])
    await user.click(within(row).getByRole("button", { name: "Remove" }))

    expect(within(row).getByRole("button", { name: "Remove" })).toHaveAttribute("aria-busy", "true")
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/operator/organizations/org-acme/scenarios/fam-smoke",
      expect.objectContaining({ method: "DELETE" }),
    )
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
    finish(json({ ...ASSIGNED, removed_at: "2026-09-30T13:00:00Z" }))
    expect(await screen.findByText("No assigned scenarios")).toBeInTheDocument()
  })

  it("assigns with the chosen arm, shows it in the list, and names a refused arm", async () => {
    const user = userEvent.setup()
    // A two-task moves scenario, so Self-reflection can be picked; the server still has the last word.
    const moves = scenario({
      task_count: 2,
      time_limits_minutes: [30, 30],
      tasks: [
        { key: "t1", name: "Task 1", time_limit_minutes: 30, dimensions: ["delegation"], label_only_dimensions: ["adaptive_flexibility"] },
        { key: "t2", name: "Task 2", time_limit_minutes: 30, dimensions: ["delegation"], label_only_dimensions: ["adaptive_flexibility"] },
      ],
    })
    client.fetchOperatorScenarioOptions.mockResolvedValue({ items: [moves] })
    fetchMock
      .mockResolvedValueOnce(json({ code: "feedback_arm_requires_two_tasks", detail: "Feedback arm needs a family with two tasks." }, 409))
      .mockResolvedValueOnce(json({ ...ASSIGNED, condition_assignment: "randomized", feedback_condition: null }, 201))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Add scenario" }))
    const dialog = await screen.findByRole("dialog")
    await user.click(await within(dialog).findByRole("radio", { name: /Generator end-to-end/ }))
    expect(within(dialog).getByRole("button", { name: "Fixed" })).toHaveAttribute("aria-pressed", "true")
    expect(within(dialog).getByRole("combobox", { name: "Arm" })).toHaveTextContent("AI feedback")
    await user.click(within(dialog).getByRole("combobox", { name: "Arm" }))
    await user.click(await screen.findByRole("option", { name: "Self-reflection" }))
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Needs a two-task scenario")

    await user.click(within(dialog).getByRole("button", { name: "Randomized" }))
    expect(within(dialog).queryByRole("combobox", { name: "Arm" })).toBeNull()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({
      items: [{ ...ASSIGNED, condition_assignment: "randomized", feedback_condition: null }],
    })
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())

    const [first, second] = fetchMock.mock.calls
    expect(JSON.parse(String(first[1]?.body))).toEqual({
      scenario_id: "fam-smoke",
      condition_assignment: "fixed",
      feedback_condition: "self_reflection",
    })
    expect(JSON.parse(String(second[1]?.body))).toEqual({ scenario_id: "fam-smoke", condition_assignment: "randomized" })
    // A different arm is different content, so it gets its own retry key.
    expect(header(second[1], "Idempotency-Key")).not.toBe(header(first[1], "Idempotency-Key"))
    const row = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    expect(within(row).getAllByRole("cell")[1]).toHaveTextContent("Randomized")
  })

  it("starts a new assign attempt after the backend rejects a reused key", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenarioOptions.mockResolvedValue({ items: [scenario()] })
    fetchMock
      .mockResolvedValueOnce(json({ code: "idempotency_key_reused", detail: "Idempotency key was used with different content." }, 409))
      .mockResolvedValueOnce(json(ASSIGNED, 201))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await user.click(await screen.findByRole("button", { name: "Add scenario" }))
    const dialog = await screen.findByRole("dialog")
    await user.click(await within(dialog).findByRole("radio", { name: /Generator end-to-end/ }))
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Try adding the scenario again.")
    await user.click(within(dialog).getByRole("button", { name: "Add scenario" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())

    const [first, second] = fetchMock.mock.calls
    expect(header(second[1], "Idempotency-Key")).not.toBe(header(first[1], "Idempotency-Key"))
  })

  it("keeps each row's Remove running while another row's Remove starts", async () => {
    const user = userEvent.setup()
    const OTHER = { ...ASSIGNED, id: "as-2", scenario_id: "fam-rd", scenario_name: "Recovery Day" }
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED, OTHER] })
    const finishes: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => finishes.push(resolve)))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    const rowA = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    const rowB = screen.getByRole("link", { name: "Recovery Day" }).closest("tr")!
    await user.click(within(rowA).getByRole("button", { name: "Remove" }))
    await user.click(within(rowB).getByRole("button", { name: "Remove" }))

    expect(within(rowA).getByRole("button", { name: "Remove" })).toHaveAttribute("aria-busy", "true")
    expect(within(rowB).getByRole("button", { name: "Remove" })).toHaveAttribute("aria-busy", "true")
    await user.click(within(rowA).getByRole("button", { name: "Remove" }))
    expect(fetchMock).toHaveBeenCalledTimes(2)

    finishes[1](json({ ...OTHER, removed_at: "2026-09-30T13:00:00Z" }))
    await waitFor(() => expect(within(rowB).getByRole("button", { name: "Remove" })).not.toHaveAttribute("aria-busy", "true"))
    expect(within(rowA).getByRole("button", { name: "Remove" })).toHaveAttribute("aria-busy", "true")
  })

  it("refreshes the assigned list when the scenario was already removed", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    fetchMock.mockResolvedValueOnce(json({ code: "scenario_assignment_not_found", detail: "Scenario is not assigned." }, 404))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    const row = (await screen.findByRole("link", { name: "Generator end-to-end smoke assessment" })).closest("tr")!
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
    await user.click(within(row).getByRole("button", { name: "Remove" }))

    expect(await screen.findByText("This scenario was already removed.")).toBeInTheDocument()
    expect(await screen.findByText("No assigned scenarios")).toBeInTheDocument()
  })

  it("uploads a CSV for one assigned scenario and lists the new batch with its counts", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await screen.findByText("No uploads")
    const csv = new File(["email\ndana@acme.example\nsam@acme.example\nlee@other.com\n"], "acme-new-hires.csv", { type: "text/csv" })
    await user.upload(screen.getByTestId("employee-csv-input"), csv)

    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByText("acme-new-hires.csv")).toBeInTheDocument()
    expect(within(dialog).getByText("2 rows · 1 skipped")).toBeInTheDocument()
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Select a scenario.")

    await user.click(within(dialog).getByRole("radio", { name: /Generator end-to-end/ }))
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))
    expect(within(dialog).getByRole("status")).toHaveTextContent("Creating links…")

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe("/api/operator/organizations/org-acme/employee-uploads")
    expect(header(init, "Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/)
    const body = init?.body as FormData
    expect(body.get("scenario_id")).toBe("fam-smoke")
    expect((body.get("file") as File).name).toBe("acme-new-hires.csv")

    client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [BATCH] })
    finish(json(BATCH, 201))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    const row = (await screen.findByText("acme-new-hires.csv")).closest("tr")!
    expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "acme-new-hires.csv",
      "Generator end-to-end smoke assessment",
      "Sep 30, 2026",
      "ops@cornell.edu",
      "2",
      "3",
      "Download links",
    ])
  })

  it("shows the invalid CSV row the upload route reports", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    fetchMock.mockResolvedValueOnce(
      json({ code: "employee_csv_invalid", detail: "CSV must be UTF-8 with valid email rows.", row: 2 }, 422),
    )
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await screen.findByText("No uploads")
    await user.upload(
      screen.getByTestId("employee-csv-input"),
      new File(["email\ndana@acme.example\nsam@acme.example,extra\n"], "acme-new-hires.csv", { type: "text/csv" }),
    )
    const dialog = await screen.findByRole("dialog")
    await user.click(within(dialog).getByRole("radio", { name: /Generator end-to-end/ }))
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Row 2 isn't valid (header not counted).")
  })

  it("starts a new upload attempt after the backend rejects a reused key", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    fetchMock
      .mockResolvedValueOnce(json({ code: "idempotency_key_reused", detail: "Idempotency key was used with different content." }, 409))
      .mockResolvedValueOnce(json(BATCH, 201))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await screen.findByText("No uploads")
    await user.upload(
      screen.getByTestId("employee-csv-input"),
      new File(["email\ndana@acme.example\n"], "acme-new-hires.csv", { type: "text/csv" }),
    )
    const dialog = await screen.findByRole("dialog")
    await user.click(within(dialog).getByRole("radio", { name: /Generator end-to-end/ }))
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("Upload failed. Try again.")
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())

    const [first, second] = fetchMock.mock.calls
    expect(header(second[1], "Idempotency-Key")).not.toBe(header(first[1], "Idempotency-Key"))
  })

  it("explains a file without email addresses instead of uploading it", async () => {
    const user = userEvent.setup()
    client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    await screen.findByText("No uploads")
    await user.upload(screen.getByTestId("employee-csv-input"), new File(["name\nDana\n"], "names.csv", { type: "text/csv" }))

    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByRole("alert")).toHaveTextContent("No email addresses found in the file.")
    await user.click(within(dialog).getByRole("radio", { name: /Generator end-to-end/ }))
    await user.click(within(dialog).getByRole("button", { name: "Create links" }))
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("keeps each batch's download running while another batch's download starts", async () => {
    const user = userEvent.setup()
    client.fetchOperatorEmployeeUploads.mockResolvedValue({
      items: [BATCH, { ...BATCH, id: "batch-2", file_name: "acme-second.csv" }],
    })
    const finishes: ((response: Response) => void)[] = []
    fetchMock.mockImplementation(() => new Promise((resolve) => finishes.push(resolve)))
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    const rowA = (await screen.findByText("acme-new-hires.csv")).closest("tr")!
    const rowB = screen.getByText("acme-second.csv").closest("tr")!
    await user.click(within(rowA).getByRole("button", { name: "Download links" }))
    await user.click(within(rowB).getByRole("button", { name: "Download links" }))

    expect(within(rowA).getByRole("button", { name: "Download links" })).toBeDisabled()
    expect(within(rowB).getByRole("button", { name: "Download links" })).toBeDisabled()
    await user.click(within(rowA).getByRole("button", { name: "Download links" }))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it("downloads a batch's links.csv with a running state", async () => {
    const user = userEvent.setup()
    client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [BATCH] })
    let finish: (response: Response) => void = () => undefined
    fetchMock.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)))
    // jsdom has no object URLs.
    const createObjectURL = vi.fn(() => "blob:links")
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() })
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined)
    renderScreen(<OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />)

    const button = await screen.findByRole("button", { name: "Download links" })
    await user.click(button)
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute("aria-busy", "true")
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/operator/organizations/org-acme/employee-uploads/batch-1/links.csv",
      expect.objectContaining({ headers: { Authorization: "Bearer op-jwt" } }),
    )

    finish(new Response("email,link\ndana@acme.example,https://acme.example/l/t\n", { headers: { "Content-Type": "text/csv" } }))
    await waitFor(() => expect(button).toBeEnabled())
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
    click.mockRestore()
  })
})
