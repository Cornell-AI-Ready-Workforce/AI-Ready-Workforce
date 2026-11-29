/**
 * The wait film on the score wait card (L711, L712). A scenario with a film
 * shows it while the card waits with no question open; every other card
 * renders as before. The film file loads once per page load, so this file
 * stubs fetch once and the film read stays cached across its tests. The failed
 * read is in wait-film-load-error.test.tsx, which gets its own module cache.
 */

import type { ReactElement } from "react"
import { renderToString } from "react-dom/server"
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"

vi.mock("next/navigation", () => {
  const router = { push: vi.fn(), refresh: vi.fn() }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: vi.fn(),
  submitFeedbackReactionAction: vi.fn(),
  submitSelfReflectionAction: vi.fn(),
  submitSelfAssessmentAction: vi.fn(),
}))

import { ScoreWaitCard, type ScoreWaitCopy } from "@/components/candidate/scoring-stepper"
import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import { SessionReflectionView } from "@/components/candidate/session-reflection-view"
import type { SelfAssessmentWait } from "@/components/candidate/self-assessment-form"
import { waitFilmUrl } from "@/components/candidate/wait-film-urls"
import type { AssessmentDebriefSnapshot, SelfReflectionSnapshot } from "@/actions/assessment-runs"
import type { WaitPhase } from "@/components/candidate/wait-phase"

const FILM_URL = "/wait-films/acme-hr.svg"
const FILM =
  '<svg xmlns="http://www.w3.org/2000/svg" class="wf" viewBox="0 0 608 342" aria-hidden="true">' +
  "<style>.wf-paused .wf *{animation-play-state:paused}</style>" +
  '<text class="wf-day" x="12" y="24">Day 1</text></svg>'

// A plain counter, not mock.calls: the Vitest config clears mocks between tests.
let filmReadCount = 0

async function fetchStub(input: RequestInfo | URL): Promise<Response> {
  if (String(input) !== FILM_URL) return new Response(null, { status: 200 })
  filmReadCount += 1
  return new Response(FILM, { status: 200, headers: { "content-type": "image/svg+xml" } })
}

function filmReads(): number {
  return filmReadCount
}

const COPY: ScoreWaitCopy = {
  headlines: { 0: "Preparing your feedback", 90: "Your reviewers are reading your session", 120: "Still writing your feedback" },
  waitLines: { 0: null, 90: "Still working.", 120: "Almost there." },
  footer: "Your report opens automatically. Do not refresh the page.",
  timedOutLines: ["Taking longer than expected.", "Contact your facilitator."],
}

function card({
  filmName,
  selfAssessment,
  timedOut = false,
  phase = 0,
}: {
  filmName: string | null
  selfAssessment: SelfAssessmentWait
  timedOut?: boolean
  phase?: WaitPhase
}) {
  return (
    <ScoreWaitCard
      copy={COPY}
      sessionId="session-1"
      stage="evaluating"
      phase={phase}
      timedOut={timedOut}
      onRefresh={() => {}}
      selfAssessment={selfAssessment}
      filmName={filmName}
    />
  )
}

// React retries a suspended render only inside an awaited act in tests.
async function renderSettled(element: ReactElement): Promise<ReturnType<typeof render>> {
  let result!: ReturnType<typeof render>
  await act(async () => {
    result = render(element)
  })
  return result
}

// The markup the card renders after every pending read settles. React's useId
// values count up across renders, so they are numbered in order of appearance.
async function settledMarkup(element: ReactElement): Promise<string> {
  const { container, unmount } = await renderSettled(element)
  const ids = new Map<string, string>()
  const markup = container.innerHTML.replace(/_r_[0-9a-z]+_/g, (id) => {
    if (!ids.has(id)) ids.set(id, `id${ids.size}`)
    return ids.get(id)!
  })
  unmount()
  return markup
}

beforeAll(() => {
  vi.stubGlobal("fetch", fetchStub)
})

afterEach(() => {
  cleanup()
})

describe("waitFilmUrl", () => {
  it("returns a URL from the film list for its three film names and null for every other value", () => {
    expect(waitFilmUrl("acme-hr")).toBe(FILM_URL)
    expect(waitFilmUrl("acme-finance")).toBe("/wait-films/acme-finance.svg")
    expect(waitFilmUrl("recovery-day-v3")).toBe("/wait-films/recovery-day-v3.svg")
    for (const name of [null, "recovery-day", "acme-legal", "constructor", "../acme-hr", "ACME-HR", ""]) {
      expect(waitFilmUrl(name)).toBeNull()
    }
  })
})

describe("ScoreWaitCard wait film", () => {
  it.each<[string, SelfAssessmentWait]>([
    ["saved", "saved"],
    ["not read", null],
  ])("shows the film for acme-hr when the self-assessment is %s and the card is not timed out", async (_, selfAssessment) => {
    await renderSettled(card({ filmName: "acme-hr", selfAssessment }))
    const film = await screen.findByTestId("wait-film")
    expect(film.querySelector("svg.wf")).not.toBeNull()
    expect(screen.getByRole("button", { name: "Pause animation" })).toBeInTheDocument()
  })

  it.each<[string, { selfAssessment: SelfAssessmentWait; timedOut?: boolean; filmName?: string }]>([
    ["the form asks", { selfAssessment: "rate" }],
    ["the report is ready", { selfAssessment: "ready" }],
    ["the self-assessment read failed", { selfAssessment: "error" }],
    ["the card timed out after the save", { selfAssessment: "saved", timedOut: true }],
    ["the card timed out with no read", { selfAssessment: null, timedOut: true }],
    ["the name has no film (saved)", { selfAssessment: "saved", filmName: "recovery-day" }],
    ["the name has no film (not read)", { selfAssessment: null, filmName: "recovery-day" }],
  ])("renders today's card, byte for byte, when %s", async (_, { filmName = "acme-hr", ...rest }) => {
    const withFilm = await settledMarkup(card({ filmName, ...rest }))
    const today = await settledMarkup(card({ filmName: null, ...rest }))
    expect(withFilm).toBe(today)
    expect(withFilm).not.toContain("wait-film")
    expect(withFilm).not.toContain("Pause animation")
  })

  it("puts the film under the stepper and its line, above the saved line, hidden from assistive technology", async () => {
    await renderSettled(card({ filmName: "acme-hr", selfAssessment: "saved", phase: 90 }))
    const film = await screen.findByTestId("wait-film")
    const status = screen.getByRole("status")
    expect(status).toContainElement(film)
    // Live announcements stop at the film's wrapper; the drawing is aria-hidden.
    expect(film.parentElement).toHaveAttribute("aria-live", "off")
    const drawing = film.querySelector("svg.wf")!.parentElement!
    expect(drawing).toHaveAttribute("aria-hidden", "true")
    expect(drawing.className).toContain("rounded-[var(--radius-box)]")
    expect(drawing.className).toContain("aspect-[608/342]")
    expect(within(status).queryByText("Day 1", { ignore: "[aria-hidden] *" })).toBeNull()
    const order = [screen.getByRole("list"), screen.getByText("Still working."), film, screen.getByText("Self-assessment saved")]
    for (let i = 1; i < order.length; i++) {
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    }
  })

  it("pauses the film in place and plays it on from the same frame, across a poll", async () => {
    const { container, rerender } = await renderSettled(card({ filmName: "acme-hr", selfAssessment: "saved" }))
    const film = await screen.findByTestId("wait-film")
    const drawing = container.querySelector("svg.wf")
    const pause = screen.getByRole("button", { name: "Pause animation" })
    expect(pause.tagName).toBe("BUTTON")
    expect(pause).toHaveAttribute("type", "button")

    fireEvent.click(pause)
    expect(film).toHaveClass("wf-paused")
    expect(screen.getByRole("button", { name: "Play animation" })).toBe(pause)

    // A poll re-renders the card at a new phase: the same drawing, still paused.
    rerender(card({ filmName: "acme-hr", selfAssessment: "saved", phase: 90 }))
    expect(container.querySelector("svg.wf")).toBe(drawing)
    expect(screen.getByTestId("wait-film")).toHaveClass("wf-paused")

    fireEvent.click(screen.getByRole("button", { name: "Play animation" }))
    expect(screen.getByTestId("wait-film")).not.toHaveClass("wf-paused")
    expect(screen.getByRole("button", { name: "Pause animation" })).toBe(pause)
    expect(container.querySelector("svg.wf")).toBe(drawing)
  })

  it("hides the pause control under reduced motion", async () => {
    await renderSettled(card({ filmName: "acme-hr", selfAssessment: "saved" }))
    await screen.findByTestId("wait-film")
    // jsdom applies no media queries; this Tailwind variant is
    // @media (prefers-reduced-motion: reduce) { display: none }.
    expect(screen.getByRole("button", { name: "Pause animation" })).toHaveClass("motion-reduce:hidden")
  })

  it("draws only the empty frame on the server and does not read the film there", () => {
    const reads = filmReads()
    const html = renderToString(card({ filmName: "acme-hr", selfAssessment: "saved" }))
    expect(html).toContain('aria-live="off"')
    expect(html).toContain("aspect-[608/342]")
    expect(html).not.toContain("<svg class=\"wf\"")
    expect(html).not.toContain("Pause animation")
    expect(filmReads()).toBe(reads)
  })
})

describe("views pass filmName to the wait card", () => {
  const PENDING: AssessmentDebriefSnapshot = {
    state: "pending",
    selfAssessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
    debrief: null,
    participantId: null,
    organizationId: null,
    error: null,
    scoringStage: "evaluating",
  }

  const REFLECTION_PENDING: SelfReflectionSnapshot = {
    state: "ready",
    error: null,
    status: {
      self_assessment: { session_id: "session-1", attempt_index: 1, required: false, recorded: null },
      session_id: "session-1",
      attempt_index: 1,
      feedback_condition: "self_reflection",
      improvement_bonus: true,
      overall_score_out_of_5: null,
      score_state: "pending",
      score_stage: "evaluating",
      score_error_detail: null,
      recorded: false,
      recorded_at: null,
      reflection: null,
      feedback_reaction_recorded: false,
      dimensions: [],
      next_attempt_start_url: null,
      next_attempt_label: null,
    },
  }

  it("SessionFeedbackView shows the film for acme-hr and none without a film name", async () => {
    await renderSettled(<SessionFeedbackView sessionId="session-1" snapshot={PENDING} filmName="acme-hr" />)
    expect(await screen.findByTestId("wait-film")).toBeInTheDocument()
    cleanup()
    await renderSettled(<SessionFeedbackView sessionId="session-1" snapshot={PENDING} filmName={null} />)
    expect(screen.queryByTestId("wait-film")).toBeNull()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
  })

  it("SessionReflectionView shows the film for acme-hr and none without a film name", async () => {
    await renderSettled(<SessionReflectionView snapshot={REFLECTION_PENDING} filmName="acme-hr" />)
    expect(await screen.findByTestId("wait-film")).toBeInTheDocument()
    cleanup()
    await renderSettled(<SessionReflectionView snapshot={REFLECTION_PENDING} filmName={null} />)
    expect(screen.queryByTestId("wait-film")).toBeNull()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
  })

  it("read the film file once for every render in this file", () => {
    expect(filmReads()).toBe(1)
  })
})
