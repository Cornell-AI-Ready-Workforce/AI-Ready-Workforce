import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const client = vi.hoisted(() => ({
  readStoredOperatorSession: vi.fn(() => ({
    status: "active",
    token: "op-jwt",
    expiresAt: new Date(Date.now() + 600_000).toISOString(),
  })),
  fetchOperatorSession: vi.fn(async () => ({ subject: "operator@cornell.edu", actor_type: "platform_operator" })),
  fetchOperatorOrganization: vi.fn(async () => ({
    organization_id: "org_ilr",
    slug: "cornell-ilr",
    name: "Cornell ILR Pilot",
    kind: "customer",
    isolation_tier: "shared",
    status: "available",
    health: { status: "ok", latency_ms: 12, detail: {} },
    usage: { window_days: 30, sessions: 1, emails_sent: 1, reports_available: 1 },
    error: null,
  })),
  fetchOperatorOrganizationActivity: vi.fn(async () => ({ organization_id: "org_ilr", status: "available", activity: null, error: null })),
  fetchOperatorAssessmentRuns: vi.fn(async () => ({
    items: [{ id: "run-1", title: "Pilot run", status: "closed", created_at: "2026-09-01T00:00:00Z", updated_at: "2026-09-02T00:00:00Z" }],
  })),
}))
vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  ...client,
}))
vi.mock("@/components/brand-mark", () => ({ BrandMark: () => null }))

import OperatorOrganizationResearchPage from "@/app/(operator)/operator/organizations/[id]/research/page"

const EXPORTS = "/api/operator/organizations/org_ilr/assessment-runs/run-1/research-export"
const fetchMock = vi.fn<(input: string, init?: RequestInit) => Promise<Response>>()
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
const job = (jobId: string, kind: string, status: string, errorCode: string | null = null) =>
  json({ job_id: jobId, kind, status, error_code: errorCode, filename: status === "completed" ? `${kind}.zip` : null })

async function renderPage() {
  const page = await OperatorOrganizationResearchPage({ params: Promise.resolve({ id: "org_ilr" }) })
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{page}</QueryClientProvider>)
  expect(await screen.findByText("Pilot run")).toBeInTheDocument()
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
  // shouldAdvanceTime keeps Testing Library's waits on real time; the test jumps the 3 s poll.
  vi.useFakeTimers({ shouldAdvanceTime: true })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe("operator research page", () => {
  it("runs a raw export as a job and downloads the zip when the job completes", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const statuses = ["running", "completed"]
    fetchMock.mockImplementation(async (input, init) => {
      if (input === `${EXPORTS}/raw` && init?.method === "POST") return json({ job_id: "job-raw", kind: "raw", status: "pending" }, 202)
      if (input === `${EXPORTS}/jobs/job-raw`) return job("job-raw", "raw", statuses.shift() ?? "completed")
      if (input === `${EXPORTS}/jobs/job-raw/download`) {
        return new Response(new Blob([new Uint8Array([0x50, 0x4b, 0x03, 0x04])]), {
          headers: { "Content-Disposition": 'attachment; filename="assessment-run-run-1-research-raw.zip"' },
        })
      }
      throw new Error(`Unexpected fetch ${input}`)
    })
    // jsdom has no object URLs.
    const createObjectURL = vi.fn(() => "blob:raw-export")
    const revokeObjectURL = vi.fn()
    Object.assign(URL, { createObjectURL, revokeObjectURL })
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined)
    await renderPage()

    const raw = screen.getByRole("button", { name: "Raw export" })
    await user.click(raw)
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(`${EXPORTS}/jobs/job-raw`, expect.anything()))
    expect(raw).toBeDisabled()
    expect(raw).toHaveAttribute("aria-busy", "true")
    expect(screen.getByRole("button", { name: "Derived export" })).toBeEnabled()
    expect(click).not.toHaveBeenCalled()

    await act(() => vi.advanceTimersByTimeAsync(3_000))
    await waitFor(() => expect(click).toHaveBeenCalledOnce())
    expect((click.mock.instances[0] as unknown as HTMLAnchorElement).download).toBe("assessment-run-run-1-research-raw.zip")
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:raw-export")
    await waitFor(() => expect(raw).toBeEnabled())
    expect(fetchMock.mock.calls.map(([input]) => input)).toEqual([
      `${EXPORTS}/raw`,
      `${EXPORTS}/jobs/job-raw`,
      `${EXPORTS}/jobs/job-raw`,
      `${EXPORTS}/jobs/job-raw/download`,
    ])
    for (const [, init] of fetchMock.mock.calls) {
      expect(new Headers(init?.headers).get("Authorization")).toBe("Bearer op-jwt")
    }
  })

  it("shows a failed job's error code and stops polling", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    fetchMock.mockImplementation(async (input, init) => {
      if (input === `${EXPORTS}/derived` && init?.method === "POST") return json({ job_id: "job-derived", kind: "derived", status: "pending" }, 202)
      if (input === `${EXPORTS}/jobs/job-derived`) return job("job-derived", "derived", "failed_permanent", "research_export_read_failed")
      throw new Error(`Unexpected fetch ${input}`)
    })
    await renderPage()

    const derived = screen.getByRole("button", { name: "Derived export" })
    await user.click(derived)

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("Derived export")
    expect(alert).toHaveTextContent("research_export_read_failed")
    expect(alert).toHaveTextContent("Export failed. Try again.")
    expect(derived).toBeEnabled()
    await act(() => vi.advanceTimersByTimeAsync(6_000))
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it("does not read a failed status read again on window focus or reconnect", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    const statuses = [json({ code: "research_export_unavailable", detail: "Research exports are unavailable. Try again later." }, 503)]
    fetchMock.mockImplementation(async (input, init) => {
      if (input === `${EXPORTS}/raw` && init?.method === "POST") return json({ job_id: "job-raw", kind: "raw", status: "pending" }, 202)
      if (input === `${EXPORTS}/jobs/job-raw`) return statuses.shift() ?? job("job-raw", "raw", "completed")
      throw new Error(`Unexpected fetch ${input}`)
    })
    await renderPage()

    await user.click(screen.getByRole("button", { name: "Raw export" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("research_export_unavailable")

    // TanStack Query reads window focus from visibilitychange and reconnect from an offline-to-online change.
    await act(async () => {
      window.dispatchEvent(new Event("visibilitychange"))
      await vi.advanceTimersByTimeAsync(3_000)
    })
    await act(async () => {
      window.dispatchEvent(new Event("offline"))
      window.dispatchEvent(new Event("online"))
      await vi.advanceTimersByTimeAsync(3_000)
    })
    expect(fetchMock.mock.calls.map(([input]) => input)).toEqual([`${EXPORTS}/raw`, `${EXPORTS}/jobs/job-raw`])
  })

  it("shows the API error when an export cannot start", async () => {
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    fetchMock.mockResolvedValue(
      json({ code: "research_export_unavailable", detail: "Research exports are unavailable. Try again later." }, 503),
    )
    await renderPage()

    const raw = screen.getByRole("button", { name: "Raw export" })
    await user.click(raw)

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("research_export_unavailable")
    expect(alert).toHaveTextContent("Research exports are unavailable. Try again later.")
    expect(raw).toBeEnabled()
    expect(fetchMock).toHaveBeenCalledOnce()
  })
})
