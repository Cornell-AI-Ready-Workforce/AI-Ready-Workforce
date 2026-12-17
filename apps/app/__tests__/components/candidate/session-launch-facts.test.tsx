import { render, screen } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { mockCookies, mockGetSession } = vi.hoisted(() => ({
  mockCookies: vi.fn(),
  mockGetSession: vi.fn(),
}))

vi.mock("next/cache", () => ({ io: vi.fn().mockResolvedValue(undefined) }))
vi.mock("next/headers", () => ({ cookies: mockCookies }))
vi.mock("next/navigation", () => ({ redirect: vi.fn() }))
vi.mock("@/lib/aiw/client", () => ({
  createAiwClientFromEnv: () => ({ getSession: mockGetSession, listSessionEvents: vi.fn() }),
}))

import CandidateSessionLaunchPage from "@/app/(candidate)/session/[id]/launch/page"
import { candidateSessionCookies } from "@/__tests__/helpers/candidate-session-cookies"
import { AiwApiError } from "@/lib/aiw/types"

const ROLE_FACT = ["Role", "You play a role on a made-up team. The people and data are invented."]
const TWO_TASKS_FACT = ["Two tasks", "There will be two isomorphic tasks."]

async function renderLaunchPage() {
  render(
    await CandidateSessionLaunchPage({
      params: Promise.resolve({ id: "session-1" }),
      searchParams: Promise.resolve({}),
    }),
  )
}

// The facts box above Begin the task, as label and line pairs.
function launchFacts() {
  return screen.queryAllByRole("term").map((term) => [term.textContent, term.nextElementSibling?.textContent])
}

describe("launch page facts box", () => {
  beforeEach(() => {
    vi.stubEnv("AIW_SESSION_BINDING_SECRET", "a".repeat(64))
    const values = candidateSessionCookies("session-1")
    mockCookies.mockResolvedValue({
      get: (name: string) => (values[name] === undefined ? undefined : { name, value: values[name] }),
    })
    mockGetSession.mockReset()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it("states the role, each task's time limit and the second task directly above Begin the task", async () => {
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "baseline_evidence", time_limit_minutes: 30 },
    })
    await renderLaunchPage()

    expect(launchFacts()).toEqual([
      ROLE_FACT,
      ["Time", "30 minutes for each task. At 0:00 your saved work will be submitted. You can pause the timer."],
      TWO_TASKS_FACT,
    ])
    const form = screen.getByRole("button", { name: "Begin the task" }).closest("form")
    expect(form?.previousElementSibling?.tagName).toBe("DL")
  })

  it("names the one task's limit and drops the Two tasks row for a single-task run", async () => {
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "single", time_limit_minutes: 45 },
    })
    await renderLaunchPage()

    expect(launchFacts()).toEqual([
      ROLE_FACT,
      ["Time", "45 minutes for the task. At 0:00 your saved work will be submitted. You can pause the timer."],
    ])
  })

  it("shows the Role and Two tasks rows and no Time row for a two-task run without a time limit", async () => {
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "baseline_evidence", time_limit_minutes: null },
    })
    await renderLaunchPage()

    expect(launchFacts()).toEqual([ROLE_FACT, TWO_TASKS_FACT])
  })

  it("shows no Time row for a run without a time limit", async () => {
    mockGetSession.mockResolvedValue({
      id: "session-1",
      policy: { attempt_role: "single", time_limit_minutes: null },
    })
    await renderLaunchPage()

    expect(launchFacts()).toEqual([ROLE_FACT])
  })

  // Without a readable session the page knows neither the time limit nor the
  // task count, so it states neither.
  it("shows only the Role row when the session is unreadable", async () => {
    mockGetSession.mockRejectedValue(
      new AiwApiError("unauthorized", { status: 401, errorCode: "unauthorized", errorDetail: "Invalid assessment session token." }),
    )
    await renderLaunchPage()

    expect(launchFacts()).toEqual([ROLE_FACT])
  })
})
