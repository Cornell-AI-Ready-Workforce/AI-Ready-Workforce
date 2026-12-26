// Upload CSV reads the picked file before the dialog shows its counts. These
// tests sit apart from ops-scenarios.test.tsx to keep that file at its size
// baseline. The setup below repeats that file's setup on purpose: its helpers
// are private to it.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, expect, it, vi } from "vitest"

const { client } = vi.hoisted(() => ({
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorOrganizationStaff: vi.fn(),
    fetchOperatorAssignedScenarios: vi.fn(),
    fetchOperatorEmployeeUploads: vi.fn(),
    uploadOperatorEmployees: vi.fn(),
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
import { ASSIGNED } from "@/__tests__/fixtures/assigned-scenario"

beforeEach(() => {
  vi.clearAllMocks()
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "ops@cornell.edu", actor_type: "platform_operator" })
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
  client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [ASSIGNED] })
  client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [] })
})

// Opens Upload CSV with a.csv, then picks b.csv, whose read waits on `read`.
async function pickReplacement(user: ReturnType<typeof userEvent.setup>) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />
    </QueryClientProvider>,
  )
  await screen.findByText("No uploads")
  await user.upload(screen.getByTestId("employee-csv-input"), new File(["a@acme.example"], "a.csv", { type: "text/csv" }))
  const dialog = await screen.findByRole("dialog")
  const replacement = new File([], "b.csv", { type: "text/csv" })
  const read = Promise.withResolvers<string>()
  Object.defineProperty(replacement, "text", { value: () => read.promise })
  await user.upload(dialog.querySelector<HTMLInputElement>('input[type="file"]')!, replacement)
  return { dialog, read }
}

it("keeps a cancelled upload closed when its replacement file finishes reading", async () => {
  const user = userEvent.setup()
  const { dialog, read } = await pickReplacement(user)
  await user.click(within(dialog).getByRole("button", { name: "Cancel" }))
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  await act(async () => read.resolve("b@acme.example"))
  expect(screen.queryByRole("dialog")).toBeNull()
})

it("uploads nothing while the replacement file is still being read", async () => {
  const user = userEvent.setup()
  const { dialog, read } = await pickReplacement(user)
  await user.click(within(dialog).getByRole("radio", { name: /Generator end-to-end/ }))
  expect(within(dialog).getByRole("button", { name: "Create links" })).toBeDisabled()
  await user.click(within(dialog).getByRole("button", { name: "Create links" }))
  expect(client.uploadOperatorEmployees).not.toHaveBeenCalled()
  await act(async () => read.resolve("b@acme.example"))
  expect(within(dialog).getByText("b.csv")).toBeInTheDocument()
})
