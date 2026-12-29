import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

const { client } = vi.hoisted(() => ({
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorOrganizationStaff: vi.fn(),
    fetchOperatorAssignedScenarios: vi.fn(),
    fetchOperatorEmployeeUploads: vi.fn(),
  },
}))
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))

// ops-portal imports this screen on demand. Load it first, or a slow import uses up the first findBy wait.
import "@/components/operator/ops-org-scenario-screens"
import { OpsOrganizationScreen } from "@/components/operator/ops-portal"
import { OperatorApiError } from "@/lib/aiw/operator-client"

const EMAIL = "robin.ames@acme.example"
const PATH = "/api/operator/organizations/org-acme/employee-reset"

const fetchMock = vi.fn<(path: string, init: RequestInit) => Promise<Response>>()
const DONE = "Task reset. Ask the employee to open the same link."
const allowed = (dryRun: boolean) => Response.json({ dry_run: dryRun, expires_at: "2027-01-11T12:00:00Z" })
const failed = (status: number, code: string, detail: string) => Response.json({ code, detail, request_id: "r1" }, { status })

beforeEach(() => {
  vi.clearAllMocks()
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "operator@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorOrganization.mockResolvedValue({
    organization_id: "org-acme",
    slug: "acme",
    name: "Acme",
    allowed_email_domain: "acme.example",
    created_at: "2026-09-30T12:00:00Z",
    status: "available",
    error: null,
  })
  client.fetchOperatorOrganizationStaff.mockResolvedValue({ items: [] })
  client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
  client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [] })
})
afterEach(() => vi.unstubAllGlobals())

async function submitEmail(user: ReturnType<typeof userEvent.setup>) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />
    </QueryClientProvider>,
  )
  await user.type(await screen.findByLabelText("Employee email"), EMAIL)
  await user.click(screen.getByRole("button", { name: "Reset task" }))
}

it("checks and resets a task with the operator bearer", async () => {
  const user = userEvent.setup()
  fetchMock.mockResolvedValueOnce(allowed(true)).mockResolvedValueOnce(allowed(false))

  await submitEmail(user)
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reset task" }))

  expect(await screen.findByText(DONE)).toBeInTheDocument()
  expect(
    fetchMock.mock.calls.map(([path, init]) => [path, init.method, new Headers(init.headers).get("authorization"), JSON.parse(String(init.body))]),
  ).toEqual([
    [PATH, "POST", "Bearer op-jwt", { email: EMAIL, dry_run: true }],
    [PATH, "POST", "Bearer op-jwt", { email: EMAIL, dry_run: false }],
  ])
})

it.each([
  ["a missing first task", () => Promise.resolve(failed(404, "employee_task_not_found", "Rejected")), "No first task found for this email."],
  ["a started task", () => Promise.resolve(failed(409, "employee_task_started", "Rejected")), "This employee already started the task."],
  ["any other refusal", () => Promise.resolve(failed(409, "employee_link_mismatch", "Rejected")), "This task cannot be reset. Contact AI-Ready Workforce."],
  ["a service failure", () => Promise.resolve(failed(503, "unavailable", "Portal API is unavailable")), "Portal API is unavailable"],
  ["a lost connection", () => Promise.reject(new TypeError("fetch failed")), "Could not reach the operator API. Check your connection and try again."],
])("shows %s of the check", async (_case, respond, message) => {
  const user = userEvent.setup()
  fetchMock.mockImplementationOnce(respond)

  await submitEmail(user)

  expect(await screen.findByRole("alert")).toHaveTextContent(message)
  expect(screen.queryByRole("dialog")).toBeNull()
})

it("shows the result of a write when the uploads read fails while it runs", async () => {
  const user = userEvent.setup()
  const write = Promise.withResolvers<Response>()
  fetchMock.mockResolvedValueOnce(allowed(true)).mockReturnValueOnce(write.promise)

  await submitEmail(user)
  await screen.findByRole("region", { name: /^Employees/, hidden: true })
  await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reset task" }))
  client.fetchOperatorEmployeeUploads.mockRejectedValue(new OperatorApiError("Portal API is unavailable", 503, "unavailable"))
  // The browser sends this event when the window comes back; it starts the reads again.
  act(() => void window.dispatchEvent(new Event("visibilitychange")))

  expect(await screen.findByText("Portal API is unavailable")).toBeInTheDocument()
  expect(screen.getByRole("dialog", { name: "Reset this task?" })).toBeInTheDocument()
  write.resolve(allowed(false))
  expect(await screen.findByText(DONE)).toBeInTheDocument()
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
})

it.each([
  ["load", () => new Promise(() => {}), () => screen.getByLabelText("Loading uploads")],
  ["cannot be read", () => Promise.reject(new OperatorApiError("Portal API is unavailable", 503, "unavailable")), () => screen.getByText("Portal API is unavailable")],
])("opens the dialog while the uploads %s", async (_case, read, uploadsState) => {
  const user = userEvent.setup()
  client.fetchOperatorEmployeeUploads.mockImplementation(read)
  fetchMock.mockResolvedValueOnce(allowed(true))

  await submitEmail(user)

  expect(await screen.findByRole("dialog", { name: "Reset this task?" })).toBeInTheDocument()
  expect(uploadsState()).toBeInTheDocument()
})

it("does not take a CSV dropped on the dialog as an upload", async () => {
  const user = userEvent.setup()
  fetchMock.mockResolvedValueOnce(allowed(true))
  const dataTransfer = { types: ["Files"], files: [new File(["email"], "fall.csv", { type: "text/csv" })] }

  await submitEmail(user)
  const dialog = await screen.findByRole("dialog", { name: "Reset this task?" })
  await screen.findByRole("region", { name: /^Employees/, hidden: true })

  // The upload handler cancels the drop; a drop it does not see stays uncanceled.
  expect(fireEvent.drop(dialog, { dataTransfer })).toBe(true)
  expect(screen.getAllByRole("dialog")).toEqual([dialog])
})

it("ends the operator session on a 401", async () => {
  const user = userEvent.setup()
  fetchMock.mockImplementationOnce(() => Promise.resolve(failed(401, "unauthorized", "Sign in required")))

  await submitEmail(user)

  expect(await screen.findByText("Your operator session has expired.")).toBeInTheDocument()
  expect(screen.queryByLabelText("Employee email")).toBeNull()
})
