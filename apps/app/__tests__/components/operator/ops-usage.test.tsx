import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { client } = vi.hoisted(() => ({
  client: {
    readStoredOperatorSession: vi.fn(),
    fetchOperatorSession: vi.fn(),
    fetchOperatorSpend: vi.fn(),
  },
}))
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react")
  const subscribe = (onChange: () => void) => {
    window.addEventListener("test:history", onChange)
    return () => window.removeEventListener("test:history", onChange)
  }
  return {
    useRouter: () => ({ push: vi.fn() }),
    // Reads the live URL and re-renders on native history updates, as Next.js does.
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
  }
})
const nativeReplaceState = window.history.replaceState.bind(window.history)
window.history.replaceState = (...args: Parameters<History["replaceState"]>) => {
  nativeReplaceState(...args)
  window.dispatchEvent(new Event("test:history"))
}
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))

// ops-portal imports this screen on demand. Load it first, or a slow import uses up the first findBy wait.
import "@/components/operator/ops-usage-screen"
import { OpsUsageScreen } from "@/components/operator/ops-portal"
import { OperatorApiError } from "@/lib/aiw/operator-client"
import type { OperatorSpendResponse } from "@/lib/aiw/types"

const metric = (spend: string, input: number, output: number, calls: number, unpriced = 0) => ({
  spend_usd: spend,
  input_tokens: input,
  output_tokens: output,
  calls,
  unpriced_calls: unpriced,
})

const USAGE: OperatorSpendResponse = {
  period: { days: 30, from_date: "2026-09-02", to_date: "2026-10-01", timezone: "America/New_York" },
  pricing_basis: "list_price_estimate",
  categories: ["scoring", "assistant", "legacy_probe"],
  total: { ...metric("45.6232387500", 36_072_070, 4_987_146, 3745, 11), missing_attribution_rejections: 2 },
  by_category: [
    { category: "scoring", ...metric("30.0000000000", 20_000_000, 3_000_000, 2000, 1) },
    { category: "assistant", ...metric("15.6200000000", 16_000_000, 1_987_146, 1700, 10) },
    { category: "legacy_probe", ...metric("0.0032387500", 72_070, 0, 45) },
  ],
  by_model: [
    { model_id: "gemini/gemini-3.8-flash", ...metric("45.6200000000", 36_000_000, 4_987_146, 3700) },
    { model_id: null, ...metric("0.0032387500", 72_070, 0, 45, 11) },
  ],
  by_organization: [
    {
      organization_id: "org-acme",
      slug: "acme",
      name: "Acme",
      status: "available",
      metric: metric("45.6232387500", 36_072_070, 4_987_146, 3745, 11),
      error: null,
    },
    {
      organization_id: "org-helix",
      slug: "helix",
      name: "Helix Foods",
      status: "error",
      metric: null,
      error: { code: "tenant_read_failed", detail: "Tenant spend data is unavailable." },
    },
  ],
  daily: [
    {
      date: "2026-09-02",
      total: metric("45.6232387500", 36_072_070, 4_987_146, 3745, 11),
      by_category: {
        scoring: metric("30.0000000000", 20_000_000, 3_000_000, 2000, 1),
        assistant: metric("15.6200000000", 16_000_000, 1_987_146, 1700, 10),
        legacy_probe: metric("0.0032387500", 72_070, 0, 45),
      },
    },
  ],
}

/** The hero total under its label; waits for the first read. */
async function hero(label = "Estimated at list price") {
  return (await screen.findByText(label, { selector: "div" })).nextElementSibling?.textContent
}

function renderScreen() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <OpsUsageScreen />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  window.history.replaceState(null, "", "/operator/usage")
  client.readStoredOperatorSession.mockReturnValue({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })
  client.fetchOperatorSession.mockResolvedValue({ subject: "operator@cornell.edu", actor_type: "platform_operator" })
  client.fetchOperatorSpend.mockResolvedValue(USAGE)
})

afterEach(() => {
  window.history.replaceState(null, "", "/")
})

describe("OpsUsageScreen", () => {
  it("shows the 30-day estimate inside the ops portal shell by default", async () => {
    renderScreen()

    expect(await hero()).toBe("$45.62")
    expect(client.fetchOperatorSpend).toHaveBeenCalledWith("op-jwt", 30, expect.any(AbortSignal))
    expect(screen.getByText("Sep 2 to Oct 1")).toBeInTheDocument()
    expect(screen.getByRole("heading", { level: 1, name: "Usage" })).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Usage" })).toHaveAttribute("aria-current", "page")
    expect(screen.getByRole("button", { name: "30 days" })).toHaveAttribute("aria-pressed", "true")
  })

  it("reads the period from the URL and writes a new pick back to it", async () => {
    window.history.replaceState(null, "", "/operator/usage?days=7")
    renderScreen()

    await hero()
    expect(client.fetchOperatorSpend).toHaveBeenCalledWith("op-jwt", 7, expect.any(AbortSignal))
    expect(screen.getByRole("button", { name: "7 days" })).toHaveAttribute("aria-pressed", "true")

    await userEvent.click(screen.getByRole("button", { name: "90 days" }))
    expect(window.location.search).toBe("?days=90")
  })

  it("switches the hero, categories and stats between spend, tokens and calls", async () => {
    renderScreen()
    await hero()

    await userEvent.click(screen.getByRole("button", { name: "Tokens" }))
    expect(await hero("Tokens")).toBe("41.1M")
    const categories = screen.getByRole("region", { name: "By category" })
    expect(within(categories).getByText("23M")).toBeInTheDocument()

    await userEvent.click(screen.getByRole("button", { name: "Calls" }))
    expect(await hero("Calls")).toBe("3,745")
    expect(within(categories).getByText("2,000")).toBeInTheDocument()
  })

  it("shows each category as a share of the selected metric", async () => {
    renderScreen()
    await hero()

    const categories = screen.getByRole("region", { name: "By category" })
    const shares = () => within(categories).getAllByText(/^<?\d+%$/).map((share) => share.textContent)
    expect(shares()).toEqual(["66%", "34%", "<1%"])

    await userEvent.click(screen.getByRole("button", { name: "Calls" }))
    expect(shares()).toEqual(["53%", "45%", "1%"])
  })

  it("shows only the categories the API sends, in its order, with an unmapped purpose under its raw key", async () => {
    client.fetchOperatorSpend.mockResolvedValue({
      ...USAGE,
      categories: ["scoring", "custom_purpose"],
      by_category: [
        { category: "scoring", ...metric("30.0000000000", 20_000_000, 3_000_000, 2000, 1) },
        { category: "custom_purpose", ...metric("0.0032387500", 72_070, 0, 45) },
      ],
    })
    renderScreen()
    await hero()

    const legend = screen.getByRole("list", { name: "Categories" })
    expect(within(legend).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Scoring",
      "custom_purpose",
    ])
    const categories = screen.getByRole("region", { name: "By category" })
    expect(within(categories).getByText("$30.00")).toBeInTheDocument()
    expect(within(categories).getByText("<$0.01")).toBeInTheDocument()
    expect(within(categories).queryByText("Assistant")).not.toBeInTheDocument()
  })

  it("shows the running state while a cached period refetches on return (30 → 7 → 30)", async () => {
    const week = { ...USAGE, period: { ...USAGE.period, days: 7, from_date: "2026-09-25" } }
    let monthReads = 0
    client.fetchOperatorSpend.mockImplementation((_token: string, days: number) => {
      if (days === 7) return Promise.resolve(week)
      monthReads += 1
      return monthReads === 1 ? Promise.resolve(USAGE) : new Promise(() => undefined)
    })
    renderScreen()
    await screen.findByText("Sep 2 to Oct 1")

    await userEvent.click(screen.getByRole("button", { name: "7 days" }))
    expect(await screen.findByText("Sep 25 to Oct 1")).toBeInTheDocument()
    expect(screen.queryByRole("status", { name: "Loading usage" })).not.toBeInTheDocument()

    await userEvent.click(screen.getByRole("button", { name: "30 days" }))
    expect(await screen.findByText("Sep 2 to Oct 1")).toBeInTheDocument()
    expect(screen.getByRole("status", { name: "Loading usage" })).toBeInTheDocument()
    expect(monthReads).toBe(2)
  })

  it("shows unpriced calls, missing attribution, unknown models and org read errors", async () => {
    renderScreen()
    await hero()

    const stat = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling?.textContent
    expect(stat("Unpriced calls")).toBe("11")
    expect(stat("Missing attribution")).toBe("2")
    expect(stat("Spend per call")).toBe("$0.012")

    const models = screen.getByRole("region", { name: "By model" })
    const unknown = within(models).getByText("? Unknown model").closest("tr")!
    expect(within(unknown).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
      "? Unknown model",
      "<$0.01",
      "72.1K",
      "0",
      "45",
      "11",
    ])

    const organizations = screen.getByRole("region", { name: "By organization" })
    const helix = within(organizations).getByText("Helix Foods").closest("tr")!
    expect(within(helix).getByText("Read error")).toBeInTheDocument()
    expect(within(helix).getByText("tenant_read_failed")).toBeInTheDocument()
    expect(within(helix).getByText("Tenant spend data is unavailable.")).toBeInTheDocument()
    expect(within(helix).getAllByText("—")).toHaveLength(5)
  })

  it("shows a running state while the first read loads", async () => {
    client.fetchOperatorSpend.mockReturnValue(new Promise(() => undefined))
    renderScreen()

    expect(await screen.findByRole("status", { name: "Loading usage" })).toBeInTheDocument()
  })

  it("shows the sanitized failure with a retry and keeps the period control", async () => {
    client.fetchOperatorSpend.mockRejectedValueOnce(
      new OperatorApiError("Operator API is unavailable.", 502, "operator_upstream_unreachable"),
    )
    renderScreen()

    expect(await screen.findByText("Couldn't load usage")).toBeInTheDocument()
    expect(screen.getByText("Operator API is unavailable.")).toBeInTheDocument()
    expect(screen.getByRole("group", { name: "Period" })).toBeInTheDocument()

    await userEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(await hero()).toBe("$45.62")
  })
})
