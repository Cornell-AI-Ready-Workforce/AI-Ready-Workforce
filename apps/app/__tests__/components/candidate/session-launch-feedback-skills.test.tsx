import { render } from "@testing-library/react"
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

const FULL_LEAD =
  "Feedback covers the quality of your deliverable and how you work with the AI assistant. We evaluate this using the 4D AI-fluency framework, which covers the following skills related to working with AI:"
const DELEGATION = "Delegation: Decide wisely what to ask AI to do, what to do yourself, and when to take back control."
const DESCRIPTION = "Description: Give the AI clear context, goals, constraints, and feedback so it can help effectively."
const DISCERNMENT = "Discernment: Critically judge whether the AI’s responses are accurate, useful, and appropriate for the task."
const DILIGENCE = "Diligence: Verify, refine, and improve the AI’s work rather than accepting it at face value."
const lead = (count: string) => `Feedback covers how you work with the AI assistant. This task looks at ${count} from the 4D AI-fluency framework:`

// The feedback block: the paragraphs after the clock paragraph, before the facts box.
async function feedbackBlock(scoringDimensions: string[] | null | undefined) {
  mockGetSession.mockResolvedValue({
    id: "session-1",
    policy: { attempt_role: "single", time_limit_minutes: 15 },
    ...(scoringDimensions === undefined ? {} : { scoring_dimensions: scoringDimensions }),
  })
  const { container } = render(
    await CandidateSessionLaunchPage({ params: Promise.resolve({ id: "session-1" }), searchParams: Promise.resolve({}) }),
  )
  const lead = Array.from(container.querySelectorAll("p")).find((p) => p.textContent?.startsWith("Feedback covers"))
  const block = Array.from(lead?.parentElement?.querySelectorAll("p") ?? [], (p) => p.textContent?.trim())
  const strong = Array.from(lead?.parentElement?.querySelectorAll("strong") ?? [], (s) => s.textContent)
  return { block, strong }
}

describe("launch page feedback skills", () => {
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

  it.each([
    ["four skills", ["delegation", "description", "discernment", "diligence"]],
    ["four skills in another order", ["diligence", "discernment", "description", "delegation"]],
    ["no scored skills on record", null],
    ["a record without the field", undefined],
  ])("keeps today's text for %s", async (_label, dimensions) => {
    const { block, strong } = await feedbackBlock(dimensions)
    expect(block).toEqual([FULL_LEAD, DELEGATION, DESCRIPTION, DISCERNMENT, DILIGENCE])
    expect(strong).toEqual(["Delegation:", "Description:", "Discernment:", "Diligence:"])
  })

  it("names one skill and shows only its line for a one-skill task", async () => {
    const { block, strong } = await feedbackBlock(["description"])
    expect(block).toEqual([lead("one skill"), DESCRIPTION])
    expect(strong).toEqual(["Description:"])
  })

  it("names two skills and shows their lines in framework order", async () => {
    const { block } = await feedbackBlock(["diligence", "delegation"])
    expect(block).toEqual([lead("two skills"), DELEGATION, DILIGENCE])
  })

  it("names three skills and shows their lines in framework order", async () => {
    const { block } = await feedbackBlock(["discernment", "diligence", "description"])
    expect(block).toEqual([lead("three skills"), DESCRIPTION, DISCERNMENT, DILIGENCE])
  })
})
