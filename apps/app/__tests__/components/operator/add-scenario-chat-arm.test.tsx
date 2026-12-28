import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { beforeEach, describe, expect, it, vi } from "vitest"

// The org detail mocks repeat ops-scenarios.test.tsx's, because that file is at
// its size baseline.
const { client } = vi.hoisted(() => ({
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorOrganization: vi.fn(),
    fetchOperatorOrganizationStaff: vi.fn(),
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

// ops-portal imports this screen on demand. Load it first, or a slow import uses up the first findBy wait.
import "@/components/operator/ops-org-scenario-screens"
import { OpsOrganizationScreen } from "@/components/operator/ops-portal"
import type { ScenarioRead } from "@/lib/aiw/types"

const FOUR_D = ["delegation", "description", "discernment", "diligence"]

// A steps_v1 scenario as GET /v1/operator/organizations/{id}/scenario-options
// returns it, with Adaptive Flexibility label-only.
function scenario(id: string, name: string, taskCount: number): ScenarioRead {
  const task = (key: string) => ({ key, name: key, time_limit_minutes: 30, dimensions: FOUR_D, label_only_dimensions: ["adaptive_flexibility"] })
  const keys = ["t1", "t2"].slice(0, taskCount)
  return {
    id, slug: id, name, status: "published", availability: "all", organization_id: null, registered: true,
    already_assigned: false, task_count: taskCount, time_limits_minutes: keys.map(() => 30), total_minutes: 30 * taskCount,
    tasks: keys.map(task), organizations: [],
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "ops@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorOrganization.mockResolvedValue({
    organization_id: "org-acme", slug: "acme", name: "Acme", allowed_email_domain: "acme.example",
    created_at: "2026-09-30T12:00:00Z", status: "available", error: null,
  })
  client.fetchOperatorOrganizationStaff.mockResolvedValue({ items: [] })
  client.fetchOperatorAssignedScenarios.mockResolvedValue({ items: [] })
  client.fetchOperatorEmployeeUploads.mockResolvedValue({ items: [] })
})

describe("Add scenario arms from the scenario options response", () => {
  // L574: the chat arm runs on one task and on two; one task blocks Self-reflection (L569).
  it("enables the chat arm for one-task and two-task families and blocks Self-reflection for a one-task one", async () => {
    const user = userEvent.setup()
    client.fetchOperatorScenarioOptions.mockResolvedValue({
      items: [
        scenario("fam-two", "Two-task family", 2),
        scenario("fam-one", "One-task family", 1),
      ],
    })
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <OpsOrganizationScreen organizationId="org-acme" orgHostBase="localhost:3000" />
      </QueryClientProvider>,
    )

    await user.click(await screen.findByRole("button", { name: "Add scenario" }))
    const dialog = await screen.findByRole("dialog")
    await user.click(await within(dialog).findByRole("radio", { name: /Two-task family/ }))
    await user.click(within(dialog).getByRole("combobox", { name: "Arm" }))
    expect(await screen.findByRole("option", { name: "Self-reflection" })).not.toHaveAttribute("aria-disabled", "true")
    const chat = screen.getByRole("option", { name: "AI feedback + chat" })
    expect(chat).not.toHaveAttribute("aria-disabled", "true")
    await user.click(chat)
    expect(within(dialog).getByRole("combobox", { name: "Arm" })).toHaveTextContent("AI feedback + chat")

    await user.click(within(dialog).getByRole("radio", { name: /One-task family/ }))
    expect(within(dialog).getByRole("combobox", { name: "Arm" })).toHaveTextContent("AI feedback + chat")
    expect(within(dialog).getByRole("button", { name: "Randomized" })).toBeDisabled()
    await user.click(within(dialog).getByRole("combobox", { name: "Arm" }))
    expect(await screen.findByRole("option", { name: "AI feedback + chat" })).not.toHaveAttribute("aria-disabled", "true")
    expect(screen.getByRole("option", { name: /Self-reflection/ })).toHaveAttribute("aria-disabled", "true")
  })
})
