/**
 * SessionFeedbackView — the Workspace-native candidate feedback surface (ADR
 * 0014 D34). Covers the two-attempt loop (feedback → Attempt 2 → feedback), the
 * per-dimension "N/5" chip, the score-pending stepper driven only by the polled
 * job stage (role="status", no time-based advancement), the overall score in
 * the overview band, the section nav, the attempt comparison chart, and the
 * retired-score card (L541-2) — still no verdict, no model confidence.
 */

import { readFileSync } from "node:fs"

import { act } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { appPath } from "../../test-paths"
import type { FeedbackLine, SelfAssessmentStatus } from "@/lib/aiw/types"

const { mockLaunchNextAttempt, mockSubmitReaction, mockSubmitReflection, mockSubmitSelfAssessment, mockPush, mockRefresh } =
  vi.hoisted(() => ({
    mockLaunchNextAttempt: vi.fn(),
    mockSubmitReaction: vi.fn(),
    mockSubmitReflection: vi.fn(),
    mockSubmitSelfAssessment: vi.fn(),
    mockPush: vi.fn(),
    mockRefresh: vi.fn(),
  }))

vi.mock("next/navigation", () => {
  const router = { push: mockPush, refresh: mockRefresh }
  return { useRouter: () => router }
})

vi.mock("@/actions/assessment-runs", () => ({
  launchNextAssessmentAttemptAction: mockLaunchNextAttempt,
  submitFeedbackReactionAction: mockSubmitReaction,
  submitSelfReflectionAction: mockSubmitReflection,
  submitSelfAssessmentAction: mockSubmitSelfAssessment,
}))

// The dual-attempt chart lazy-loads Recharts; mock it (as the chart's own test
// does) so the SR data table and heading render deterministically without the
// real SVG layout.
vi.mock("recharts", () => ({
  ResponsiveContainer: ({ children }: { children: React.ReactNode }) => (
    <div data-testid="responsive-container">{children}</div>
  ),
  BarChart: ({ children, data }: { children: React.ReactNode; data: unknown[] }) => (
    <div data-testid="bar-chart" data-row-count={data.length}>
      {children}
    </div>
  ),
  Bar: ({ children }: { children?: React.ReactNode }) => <div data-testid="bar">{children}</div>,
  XAxis: () => null,
  YAxis: () => null,
  CartesianGrid: () => null,
  LabelList: () => null,
  Legend: () => null,
}))

import { SessionFeedbackView } from "@/components/candidate/session-feedback-view"
import type { AssessmentDebriefSnapshot, ScoringStage, SelfAssessmentReadResult } from "@/actions/assessment-runs"

interface SectionOverride {
  key: string
  label: string
  definition?: string
  subtitle?: string
  score: number | null
  prior_attempt_score?: number
  score_out_of_5: number | null
}

function feedbackLine(lineId: string, line: string): FeedbackLine {
  return { line_id: lineId, line, move_id: null, quote: null, observation: null, why: "", try_message: null, is_top_tip: false }
}

function section(o: SectionOverride) {
  return {
    key: o.key,
    label: o.label,
    definition: o.definition ?? `What ${o.label} measures.`,
    subtitle: o.subtitle ?? `${o.label} gloss`,
    score: o.score,
    ...(o.prior_attempt_score != null ? { prior_attempt_score: o.prior_attempt_score } : {}),
    score_out_of_5: o.score_out_of_5,
    did_well: [feedbackLine(`${o.key}-did-well`, `You did ${o.label} well.`)],
    improve: [feedbackLine(`${o.key}-improve`, `Improve ${o.label}.`)],
  }
}

function readySnapshot(): AssessmentDebriefSnapshot {
  return {
    selfAssessment: null,
    state: "ready",
    participantId: "candidate-1",
    organizationId: "org-1",
    error: null,
    debrief: {
      session_id: "session-1",
      feedback_condition: "ai_feedback",
      improvement_bonus: false,
      self_reflection_recorded: true,
      self_reflection_dimensions: [],
      self_reflection: null,
      overall_score: 0.9,
      overall_score_out_of_5: 5,
      run_id: "run-1",
      attempt_group_id: null,
      attempt_index: null,
      attempt_role: "single",
      source_session_id: null,
      source_pack_variant: null,
      participant_id: "participant-1",
      participant_email: "candidate@example.test",
      fluency_sections: [
        section({ key: "delegation", label: "Delegation", score: 0.82, score_out_of_5: 4 }),
        section({ key: "description", label: "Description", score: 0.8, score_out_of_5: 4 }),
        section({ key: "discernment", label: "Discernment", score: 0.86, score_out_of_5: 4 }),
        section({ key: "diligence", label: "Diligence", score: 0.4, score_out_of_5: 2 }),
      ],
      internal_report_path: null,
      next_attempt_start_url: null,
      next_attempt_label: null,
    },
  }
}

// Issue #433: a poll tick refreshes after its conditional read resolves.
async function advancePolls(ms: number): Promise<void> {
  await act(() => vi.advanceTimersByTimeAsync(ms))
}

function withDebrief(overrides: Record<string, unknown>): AssessmentDebriefSnapshot {
  const base = readySnapshot()
  return { ...base, debrief: { ...base.debrief!, ...overrides } }
}

// A completed pointer tap: the full Chromium sequence (pointerdown → pointerup →
// click). The trailing click is what actually toggles the gloss, so fragments
// (an isolated pointerdown) must not stand in for it.
function tap(element: HTMLElement, pointerType: "touch" | "mouse"): void {
  fireEvent.pointerDown(element, { pointerType })
  fireEvent.pointerUp(element, { pointerType })
  fireEvent.click(element)
}

const USEFULNESS_QUESTION = "How useful was the feedback and reflection activity on this page?"
const WAIT_LINE_90 = "Still working. Most reports take two to three minutes."
const WAIT_LINE_120 = "Almost there. Your report opens on its own."
const TERMINAL_QUESTION = "How useful was the feedback on this page?"
const SELF_ASSESSMENT_QUESTION = "How well do you think you did on the task?"
const SELF_ASSESSMENT_NOT_REQUIRED: SelfAssessmentStatus = {
  session_id: "session-1",
  attempt_index: 1,
  required: false,
  recorded: null,
}
const SELF_ASSESSMENT_REQUIRED: SelfAssessmentStatus = { ...SELF_ASSESSMENT_NOT_REQUIRED, required: true }
const SELF_ASSESSMENT_RECORDED: SelfAssessmentStatus = {
  ...SELF_ASSESSMENT_NOT_REQUIRED,
  recorded: { rating: 4, comment: null, recorded_at: "2026-10-16T10:00:00Z" },
}

// L282: the items of the "To begin Task 2:" alert, or none while it is absent.
function gapItems(): string[] {
  const gaps = screen.queryAllByRole("alert").find((node) => node.textContent?.startsWith("To begin Task 2:"))
  return gaps ? within(gaps).getAllByRole("listitem").map((item) => item.textContent ?? "") : []
}

function reflectionDimensions() {
  return (["delegation", "description", "discernment", "diligence"] as const).map((key) => ({
    key,
    label: key,
    subtitle: "Reflection",
    definition: key,
  }))
}

describe("SessionFeedbackView", () => {
  beforeEach(() => {
    mockLaunchNextAttempt.mockReset()
    mockSubmitReaction.mockReset()
    mockSubmitReflection.mockReset()
    mockSubmitSelfAssessment.mockReset()
    window.sessionStorage.clear()
    mockPush.mockReset()
    mockRefresh.mockReset()
    // Each poll's conditional read reports a change unless a test says otherwise.
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 200 })))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it("renders the raw overall score band, per-dimension chips, no verdict/confidence", () => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    expect(screen.getByText("AI FLUENCY ASSESSMENT")).toBeInTheDocument()
    expect(container).not.toHaveTextContent("abcdef12")
    expect(screen.getByRole("heading", { name: "How you worked with AI" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /switch to (?:light|dark) theme/i })).not.toBeInTheDocument()
    expect(container).not.toHaveTextContent(/Scored on the 4D AI fluency framework/i)
    expect(screen.queryByText(/the system has analyzed how you completed/i)).toBeNull()
    expect(container).not.toHaveTextContent(/survey files/i)

    // The backend's shown overall (5/5) is the overview band's prominent
    // number, with NO weight badge (OD2b).
    expect(screen.getByTestId("report-overview")).toHaveTextContent("5/5 overall")
    expect(container.textContent).not.toMatch(/2\s*×|×\s*2|weighted|weight/i)

    for (const label of ["Delegation", "Description", "Discernment", "Diligence"]) {
      expect(screen.getByRole("heading", { level: 2, name: new RegExp(label) })).toBeInTheDocument()
    }
    // Backend-authoritative whole-number chips (score_out_of_5) show only N/5
    // (owner pick 2B).
    expect(screen.getAllByTestId("dimension-chip").map((node) => node.textContent)).toEqual([
      "4/5",
      "4/5",
      "4/5",
      "2/5",
    ])

    expect(container.textContent).not.toMatch(/confidence/i)
    expect(container.textContent).not.toMatch(/\/\s*100/)
  })

  it("renders an incomplete overall result as not yet observed", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          overall_score: null,
          overall_score_out_of_5: null,
        })}
      />,
    )

    const overview = screen.getByTestId("report-overview")
    expect(overview).toHaveTextContent("Not yet observed")
    expect(overview).not.toHaveTextContent("/5 overall")
  })

  it("navigates to the overview and every dimension section through plain in-page anchors", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    const nav = screen.getByRole("navigation", { name: "Report sections" })
    expect(within(nav).getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Overview",
      "Delegation",
      "Description",
      "Discernment",
      "Diligence",
    ])

    // Every pill targets an element that exists — a fragment href, no router push.
    for (const link of within(nav).getAllByRole("link")) {
      const target = link.getAttribute("href") ?? ""
      expect(target.startsWith("#")).toBe(true)
      expect(document.getElementById(target.slice(1))).not.toBeNull()
    }
    expect(mockPush).not.toHaveBeenCalled()

    // One bordered card per dimension, each anchored by its backend key.
    const delegation = screen
      .getByRole("heading", { level: 2, name: /Delegation/ })
      .closest("[id^='report-section-']") as HTMLElement
    expect(delegation.id).toBe("report-section-delegation")
    expect(within(delegation).getByText("What you did well")).toBeInTheDocument()
    expect(within(delegation).getByText("Ways to improve")).toBeInTheDocument()
    expect(within(delegation).getByText("You did Delegation well.")).toBeInTheDocument()
    expect(within(delegation).getByText("Improve Delegation.")).toBeInTheDocument()
  })

  it("groups the four dimensions under 'How you worked', with no Output group", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    const howYouWorked = screen.getByText("How you worked", { selector: "p" })
    const diligenceCard = screen
      .getByRole("heading", { level: 2, name: /Diligence/ })
      .closest("[id^='report-section-']") as HTMLElement
    expect(howYouWorked.compareDocumentPosition(diligenceCard) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.queryByText("Output", { selector: "p" })).toBeNull()
  })

  it("hides the unscored Adaptive Flexibility card and its nav pill on Task 1 (owner call 2026-09-05)", () => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    expect(screen.queryByRole("heading", { level: 2, name: /Adaptive Flexibility/ })).toBeNull()
    const nav = screen.getByRole("navigation", { name: "Report sections" })
    expect(within(nav).queryByRole("link", { name: "Adaptive Flexibility" })).toBeNull()
    expect(container.textContent).not.toMatch(/adjust your approach/i)
  })

  it("renders the attempt-comparison chart, with whole-number scores, when sections carry a prior-attempt score", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          fluency_sections: [
            section({
              key: "delegation",
              label: "Delegation",
              score: 0.78,
              prior_attempt_score: 0.63,
              score_out_of_5: 4,
            }),
            section({
              key: "discernment",
              label: "Discernment",
              score: 0.61,
              prior_attempt_score: 0.42,
              score_out_of_5: 3,
            }),
          ],
        })}
      />,
    )

    expect(
      screen.getByRole("heading", { name: "Change after feedback" }),
    ).toBeInTheDocument()
    // Normalized 0–1 values fiveScale to whole numbers: Delegation prior 0.63 → 3,
    // current 0.78 → 4; no decimals leak.
    const delegationRow = screen.getByRole("rowheader", { name: "Delegation" }).closest("tr") as HTMLElement
    expect(within(delegationRow).getByText("3 out of 5")).toBeInTheDocument()
    expect(within(delegationRow).getByText("4 out of 5")).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/0\.\d/)
  })

  it("renders no attempt-comparison chart when no section carries a prior-attempt score", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)
    expect(
      screen.queryByRole("heading", { name: "Change after feedback" }),
    ).toBeNull()
    expect(screen.queryByRole("table")).toBeNull()
  })

  it("includes current-only sections when another section establishes an attempt comparison", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          fluency_sections: [
            section({ key: "delegation", label: "Delegation", score: 0.78, prior_attempt_score: 0.63, score_out_of_5: 4 }),
            // No prior score — included from the scored-dimension union, never zero-filled.
            section({ key: "description", label: "Description", score: 0.8, score_out_of_5: 4 }),
            section({ key: "discernment", label: "Discernment", score: 0.61, prior_attempt_score: 0.42, score_out_of_5: 3 }),
          ],
        })}
      />,
    )

    const table = screen.getByRole("table")
    expect(within(table).getByRole("rowheader", { name: "Delegation" })).toBeInTheDocument()
    expect(within(table).getByRole("rowheader", { name: "Discernment" })).toBeInTheDocument()
    const descriptionRow = within(table).getByRole("rowheader", { name: "Description" }).closest("tr") as HTMLElement
    expect(within(descriptionRow).getByText("Not yet observed")).toBeInTheDocument()
    expect(within(descriptionRow).getByText("4 out of 5")).toBeInTheDocument()
    expect(within(table).getAllByRole("row")).toHaveLength(4)
  })

  it("keeps a legitimate prior score of 0 in the chart (0 is not treated as absent)", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          fluency_sections: [
            section({ key: "diligence", label: "Diligence", score: 0.6, prior_attempt_score: 0, score_out_of_5: 3 }),
          ],
        })}
      />,
    )

    const row = screen.getByRole("rowheader", { name: "Diligence" }).closest("tr") as HTMLElement
    // fiveScale floors observed scores at 1 (band minimum), so a raw prior
    // of 0 stays in the chart as 1 out of 5 — present, never absent.
    expect(within(row).getByText("1 out of 5")).toBeInTheDocument()
    expect(within(row).getByText("3 out of 5")).toBeInTheDocument()
  })

  it("includes a prior-only section alongside a dimension scored in both attempts", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          fluency_sections: [
            section({
              key: "delegation",
              label: "Delegation",
              score: null,
              prior_attempt_score: 0.6,
              score_out_of_5: null,
            }),
            section({
              key: "diligence",
              label: "Diligence",
              score: 0.8,
              prior_attempt_score: 0.4,
              score_out_of_5: 4,
            }),
          ],
        })}
      />,
    )

    const table = screen.getByRole("table")
    const delegationRow = within(table).getByRole("rowheader", { name: "Delegation" }).closest("tr") as HTMLElement
    expect(within(delegationRow).getByText("3 out of 5")).toBeInTheDocument()
    expect(within(delegationRow).getByText("Not yet observed")).toBeInTheDocument()
    const diligenceRow = within(table).getByRole("rowheader", { name: "Diligence" }).closest("tr") as HTMLElement
    expect(within(diligenceRow).getByText("2 out of 5")).toBeInTheDocument()
    expect(within(diligenceRow).getByText("4 out of 5")).toBeInTheDocument()
  })

  const discernmentDefinition =
    "Critically evaluating AI output against the actual evidence before it ships."

  function discernmentGlossSnapshot(): AssessmentDebriefSnapshot {
    return withDebrief({
      fluency_sections: [
        section({
          key: "discernment",
          label: "Discernment",
          score: 0.86,
          score_out_of_5: 4,
          definition: discernmentDefinition,
        }),
      ],
    })
  }

  it("keeps the dimension heading's accessible name unchanged by the gloss trigger", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    // The label excludes both the separate subtitle and the definition widget.
    expect(
      screen.getByRole("heading", { level: 2, name: "Discernment" }),
    ).toBeInTheDocument()
  })

  it("reveals the definition gloss on hover, including Discernment's double-weight sentence", async () => {
    const user = userEvent.setup()
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)

    // Hover/focus-revealed only — the gloss is not visible until the trigger opens.
    expect(screen.queryByText(discernmentDefinition)).toBeNull()

    await user.hover(screen.getByRole("button", { name: "What Discernment measures" }))

    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()
  })

  it("reveals the definition gloss on keyboard focus", async () => {
    const user = userEvent.setup()
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)

    // The report begins with its section-nav pills, then the document's gloss
    // trigger; focus-visible still opens the tooltip for keyboard users.
    await user.tab()
    expect(screen.getByRole("link", { name: "Overview" })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("link", { name: "Discernment" })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole("button", { name: "What Discernment measures" })).toHaveFocus()
    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()
  })

  it("opens the gloss on a completed touch tap and dismisses on a second tap (survives the trailing click)", async () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    const trigger = screen.getByRole("button", { name: "What Discernment measures" })
    expect(screen.queryByText(discernmentDefinition)).toBeNull()

    // Full sequence — the gloss must stay open through the trailing click that
    // Chromium fires after a touch (closeOnClick disabled).
    tap(trigger, "touch")
    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()

    // A second full tap dismisses it (controlled toggle — it does not stick open).
    tap(trigger, "touch")
    await waitFor(() => expect(screen.queryByText(discernmentDefinition)).toBeNull())
  })

  it("does not open the gloss when a touch pointerdown becomes a scroll (pointercancel, no click)", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    const trigger = screen.getByRole("button", { name: "What Discernment measures" })
    // Gesture starts then turns into a scroll: no completed click fires.
    fireEvent.pointerDown(trigger, { pointerType: "touch" })
    fireEvent.pointerCancel(trigger, { pointerType: "touch" })
    expect(screen.queryByText(discernmentDefinition)).toBeNull()
  })

  it("does not open the gloss on a bare mouse click (hover governs mouse)", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    tap(screen.getByRole("button", { name: "What Discernment measures" }), "mouse")
    expect(screen.queryByText(discernmentDefinition)).toBeNull()
  })

  it("does not let a stale modality toggle a keyboard/AT click after a touch tap (one-shot ref)", async () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    const trigger = screen.getByRole("button", { name: "What Discernment measures" })

    // A completed touch tap consumes the modality and opens the gloss.
    tap(trigger, "touch")
    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()

    // A keyboard Enter / AT-synthesized click arrives with NO preceding pointerdown;
    // the one-shot ref is already null, so it must be a no-op (not a stale "touch"
    // toggle). We prove that end-to-end: a real second tap is the 2nd toggle and
    // closes the gloss — if the keyboard click had wrongly toggled it shut, this
    // tap would re-open instead.
    fireEvent.click(trigger)
    tap(trigger, "touch")
    await waitFor(() => expect(screen.queryByText(discernmentDefinition)).toBeNull())
  })

  it("does not open the gloss on a ghost click after a cancelled scroll (modality cleared)", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    const trigger = screen.getByRole("button", { name: "What Discernment measures" })

    // Gesture starts as touch then cancels (scroll) — the modality is cleared.
    fireEvent.pointerDown(trigger, { pointerType: "touch" })
    fireEvent.pointerCancel(trigger, { pointerType: "touch" })
    // A trailing ghost click (no fresh pointerdown) must not inherit the cleared
    // "touch" and open the gloss.
    fireEvent.click(trigger)
    expect(screen.queryByText(discernmentDefinition)).toBeNull()
  })

  it("dismisses the gloss on an outside tap", async () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    tap(screen.getByRole("button", { name: "What Discernment measures" }), "touch")
    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()

    // Outside-press dismissal comes from the primitive (not closeOnClick).
    fireEvent.pointerDown(document.body)
    fireEvent.pointerUp(document.body)
    fireEvent.click(document.body)
    await waitFor(() => expect(screen.queryByText(discernmentDefinition)).toBeNull())
  })

  it("dismisses the gloss on Escape", async () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={discernmentGlossSnapshot()} />)
    tap(screen.getByRole("button", { name: "What Discernment measures" }), "touch")
    expect(await screen.findByText(discernmentDefinition, {}, { timeout: 2000 })).toBeInTheDocument()

    fireEvent.keyDown(document, { key: "Escape" })
    await waitFor(() => expect(screen.queryByText(discernmentDefinition)).toBeNull())
  })

  it("runs the genuine two-attempt loop: Attempt-1 feedback → launch → Attempt-2 feedback", async () => {
    const user = userEvent.setup()
    mockLaunchNextAttempt.mockResolvedValue({
      ok: true,
      error: null,
      sessionStartUrl: "/session/attempt-2-session/start",
      resumeUrl: "/session/attempt-2-session/start",
    })

    const { rerender } = render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_index: 1,
          attempt_role: "baseline_evidence",
          next_attempt_start_url: "/assessments/pro-intake/start?token=attempt-2-token",
          next_attempt_label: "Start Attempt 2",
          // Reaction already recorded → the mandatory-reaction gate is satisfied and
          // the transition renders (the gate itself is covered by its own test).
          feedback_reaction_recorded: true,
        })}
        timeLimitMinutes={30}
      />,
    )

    // Attempt-1 feedback, with the required D88 hand-off and NO terminal confirmation.
    expect(screen.getByText("AI FLUENCY ASSESSMENT · TASK 1")).toBeInTheDocument()
    expect(
      screen.getByText(
        "Next: a second task. New scenario, same 30 minutes. The clock starts when you begin.",
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: /you’re all set/i })).not.toBeInTheDocument()

    // Launch the second task: the pilot start path is handed to the launch action,
    // and the returned bootstrap URL is pushed.
    await user.click(screen.getByRole("button", { name: /begin task 2/i }))
    expect(mockLaunchNextAttempt).toHaveBeenCalledWith("/assessments/pro-intake/start?token=attempt-2-token")
    expect(mockPush).toHaveBeenCalledWith(
      "/session/attempt-2-session/start",
    )

    // Landing on the Attempt-2 feedback (final memo): terminal confirmation, no hand-off.
    rerender(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_index: 2,
          attempt_role: "final_memo",
          feedback_reaction_recorded: true,
        })}
      />,
    )
    expect(screen.getByText("AI FLUENCY ASSESSMENT · TASK 2")).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(/Scored on the 4D AI fluency framework/i)
    expect(screen.getByRole("heading", { name: /you’re all set/i })).toBeInTheDocument()
    expect(
      screen.getByText("Your feedback is above. You can close this tab when you’re done."),
    ).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: /try again/i })).not.toBeInTheDocument()
  })

  it("frames the second task as required — no optional / decline / skip affordance (D87/D88)", () => {
    const { container } = render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_index: 1,
          attempt_role: "baseline_evidence",
          next_attempt_start_url: "/assessments/pro-intake/start?token=attempt-2-token",
          feedback_reaction_recorded: true,
        })}
        timeLimitMinutes={30}
      />,
    )

    // Revisit with the reaction already recorded: the action is present and ENABLED.
    expect(screen.getByRole("button", { name: /begin task 2/i })).toBeEnabled()
    expect(
      screen.getByText(
        "Next: a second task. New scenario, same 30 minutes. The clock starts when you begin.",
      ),
    ).toBeInTheDocument()
    // The required transition carries no way to decline or skip Attempt 2.
    expect(container.textContent).not.toMatch(/optional/i)
    expect(container.textContent).not.toMatch(/try again/i)
    expect(container.textContent).not.toMatch(/\bskip\b/i)
    expect(container.textContent).not.toMatch(/\bdecline\b/i)
  })

  it("puts the usefulness question after the Reflect boxes with no Submit, and a press without an answer flags the question and launches nothing", async () => {
    const user = userEvent.setup()
    const dimensions = reflectionDimensions()
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_index: 1,
          attempt_role: "baseline_evidence",
          self_reflection_recorded: false,
          self_reflection_dimensions: dimensions,
          next_attempt_start_url: "/assessments/pro-intake/start?token=attempt-2-token",
          feedback_reaction_recorded: false,
        })}
      />,
    )

    // One action on the page: no Submit anywhere on the between-task surface.
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull()
    const question = screen.getByText(USEFULNESS_QUESTION)
    const boxes = screen.getAllByRole("textbox")
    expect(boxes).toHaveLength(2)
    // The question follows the boxes in document order.
    expect(boxes[1].compareDocumentPosition(question) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()

    // L282: Begin Task 2 stays clickable; a press with a gap explains it instead.
    const action = screen.getByRole("button", { name: /begin task 2/i })
    boxes.forEach((field, index) => fireEvent.change(field, { target: { value: (index ? "b" : "a").repeat(100) } }))
    expect(action).toBeEnabled()
    // The focused option itself must carry the error when focus lands; a screen
    // reader may skip the group's description.
    const firstOption = screen.getByRole("button", { name: "Not at all" })
    const atFocus: (string | null | undefined)[] = []
    firstOption.addEventListener("focus", () => {
      atFocus.push(document.getElementById(firstOption.getAttribute("aria-describedby") ?? "")?.textContent)
    })

    await user.click(action)

    expect(atFocus).toEqual(["Answer the question about the feedback."])
    expect(gapItems()).toEqual(["Answer the question about the feedback."])
    const options = screen.getByRole("group", { name: USEFULNESS_QUESTION })
    expect(options).toHaveAccessibleDescription("Answer the question about the feedback.")
    expect(firstOption).toHaveFocus()
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole("button", { name: "Moderately" }))
    expect(gapItems()).toEqual([])
    expect(options).not.toHaveAccessibleDescription()
  })

  it("lists a short box before the unanswered question, focuses the box, and records nothing", async () => {
    const user = userEvent.setup()
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_index: 1, attempt_role: "baseline_evidence", self_reflection_recorded: false,
      self_reflection_dimensions: reflectionDimensions(), feedback_reaction_recorded: false,
      next_attempt_start_url: "/assessment/start?token=second",
    })} />)
    const fields = screen.getAllByRole("textbox")
    fireEvent.change(fields[0], { target: { value: "a".repeat(100) } })
    fireEvent.change(fields[1], { target: { value: "Too short." } })

    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    expect(gapItems()).toEqual([
      "Write at least 100 characters in “What to improve next”.",
      "Answer the question about the feedback.",
    ])
    expect(fields[1]).toHaveAccessibleDescription("At least 100 characters.")
    expect(fields[1]).toHaveFocus()
    expect(fields[0]).not.toHaveAttribute("aria-invalid")
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
  })

  it("renders no second-task action for a session without a second attempt", () => {
    // A single-attempt sitting (readySnapshot): no baseline hand-off, so the button
    // is absent — never invented where there is no Attempt 2.
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)
    expect(screen.queryByRole("button", { name: /begin task 2/i })).toBeNull()
  })

  it("keeps the between-task reminder and reflection off the final report", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_role: "final_memo", attempt_index: 2, improvement_bonus: true,
    })} />)
    expect(screen.queryByText(/^Reminder:/)).not.toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: "Reflect on Task 1" })).not.toBeInTheDocument()
  })

  it("records the reflection, then the reaction, then launches on one Begin Task 2 press", async () => {
    const user = userEvent.setup()
    const dimensions = reflectionDimensions()
    const reflection = { did_well: "a".repeat(100), improve_next: "b".repeat(100) }
    mockSubmitReflection.mockResolvedValue({ ok: true, error: null, status: {
      recorded: true, reflection, next_attempt_start_url: "/assessment/start?token=second",
    } })
    mockSubmitReaction.mockResolvedValueOnce({ ok: false, error: "Reaction could not be saved." })
    mockLaunchNextAttempt.mockResolvedValue({ ok: true, error: null, sessionStartUrl: "/session/task-2/start", resumeUrl: "/session/task-2/start" })
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_index: 1, attempt_role: "baseline_evidence", self_reflection_recorded: false,
      self_reflection_dimensions: dimensions, feedback_reaction_recorded: false,
      next_attempt_start_url: "/assessment/start?token=second", improvement_bonus: true,
    })} />)
    expect(screen.getByRole("link", { name: "Reflect" })).toHaveAttribute("href", "#report-reflection")
    expect(screen.getByText(/^Reminder: You are eligible/)).toHaveTextContent("Reminder: You are eligible to earn a $2 bonus if you improve your overall score on the second task. Take this opportunity to think about how to achieve this.")
    expect(screen.getByText("$2 bonus").tagName).toBe("STRONG")

    const fields = screen.getAllByRole("textbox")
    fireEvent.change(fields[0], { target: { value: reflection.did_well } })
    fireEvent.change(fields[1], { target: { value: reflection.improve_next } })
    fireEvent.click(screen.getByRole("button", { name: "Slightly" }))
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))

    // The reaction failed, so nothing launched; the reflection is already saved.
    expect(await screen.findByText("Reaction could not be saved.")).toBeInTheDocument()
    expect(mockSubmitReflection).toHaveBeenCalledWith("session-1", reflection)
    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "slightly")
    expect(mockSubmitReflection.mock.invocationCallOrder[0]).toBeLessThan(mockSubmitReaction.mock.invocationCallOrder[0])
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
    fields.forEach((field) => expect(field).toHaveAttribute("readonly"))

    // The retry re-sends only the reaction, then launches.
    mockSubmitReaction.mockResolvedValueOnce({ ok: true, error: null })
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).toHaveBeenCalledOnce()
    expect(mockLaunchNextAttempt).toHaveBeenCalledWith("/assessment/start?token=second")
  })

  it("does not send a reaction or launch when reflection recording fails", async () => {
    const user = userEvent.setup()
    mockSubmitReflection.mockResolvedValue({ ok: false, error: "Reflection could not be saved.", status: null })
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_index: 1, attempt_role: "baseline_evidence", self_reflection_recorded: false,
      self_reflection_dimensions: reflectionDimensions(), feedback_reaction_recorded: false,
      next_attempt_start_url: "/assessment/start?token=second",
    })} />)
    screen.getAllByRole("textbox").forEach((field) => fireEvent.change(field, { target: { value: "x".repeat(100) } }))
    fireEvent.click(screen.getByRole("button", { name: "Not at all" }))
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    expect(await screen.findByRole("alert")).toHaveTextContent("Reflection could not be saved.")
    expect(mockSubmitReaction).not.toHaveBeenCalled()
    expect(mockLaunchNextAttempt).not.toHaveBeenCalled()
    expect(screen.queryByText(/^Reminder:/)).not.toBeInTheDocument()
  })

  it("renders the canonical recorded answers on reload and saves only a missing reaction", async () => {
    const user = userEvent.setup()
    const reflection = { did_well: "Canonical strength ".repeat(8), improve_next: "Canonical next step ".repeat(8) }
    window.sessionStorage.setItem("aiw-self-reflection-session-1", JSON.stringify({ did_well: "stale local draft" }))
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    mockLaunchNextAttempt.mockResolvedValue({ ok: true, error: null, sessionStartUrl: "/session/task-2/start", resumeUrl: "/session/task-2/start" })
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_index: 1, attempt_role: "baseline_evidence", self_reflection_recorded: true,
      self_reflection_dimensions: reflectionDimensions(), self_reflection: reflection,
      feedback_reaction_recorded: false, next_attempt_start_url: "/assessment/start?token=second",
    })} />)
    const fields = screen.getAllByRole("textbox")
    expect(fields[0]).toHaveValue(reflection.did_well)
    fields.forEach((field) => expect(field).toHaveAttribute("readonly"))
    fireEvent.click(screen.getByRole("button", { name: "Extremely" }))
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "extremely")
  })

  it("hides the question and launches directly when both records already exist", async () => {
    const user = userEvent.setup()
    mockLaunchNextAttempt.mockResolvedValue({ ok: true, error: null, sessionStartUrl: "/session/task-2/start", resumeUrl: "/session/task-2/start" })
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({
      attempt_index: 1, attempt_role: "baseline_evidence", self_reflection_recorded: true,
      self_reflection_dimensions: reflectionDimensions(),
      self_reflection: { did_well: "a".repeat(100), improve_next: "b".repeat(100) },
      feedback_reaction_recorded: true, next_attempt_start_url: "/assessment/start?token=second",
    })} />)
    expect(screen.queryByText(USEFULNESS_QUESTION)).toBeNull()
    await user.click(screen.getByRole("button", { name: "Begin Task 2" }))
    await waitFor(() => expect(mockLaunchNextAttempt).toHaveBeenCalledOnce())
    expect(mockSubmitReflection).not.toHaveBeenCalled()
    expect(mockSubmitReaction).not.toHaveBeenCalled()
  })

  it("reveals the final-attempt completion code after the reaction is recorded", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    const { rerender } = render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          completion_code: null, // backend withholds it until this session's reaction lands
          feedback_reaction_recorded: false,
        })}
      />,
    )

    // Pre-reaction: no completion code and no "all set" close-tab prompt; the
    // reaction card is the only next step (D88: no path past feedback).
    expect(screen.queryByLabelText("Completion code")).toBeNull()
    expect(screen.queryByRole("heading", { name: /you’re all set/i })).toBeNull()
    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Very" }))
    await user.click(screen.getByRole("button", { name: "Submit" }))

    // The reaction posts and a debrief refresh is requested, but NOTHING reveals from
    // the stale props: on a terminal sitting the step holds its finalizing state and
    // neither the completion code nor the "all set" prompt appears until the refreshed
    // record lands (a slow/failed refresh must never tell a paid participant to leave).
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled())
    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Submitting" })).toBeDisabled()
    expect(screen.queryByLabelText("Completion code")).toBeNull()
    expect(screen.queryByRole("heading", { name: /you’re all set/i })).toBeNull()

    // The refreshed debrief carries feedback_reaction_recorded + the now-unlocked
    // code; the step collapses and the completion surface + terminal confirmation appear.
    rerender(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_role: "final_memo",
          completion_code: "DONE42",
          feedback_reaction_recorded: true,
        })}
      />,
    )
    expect(screen.queryByText(TERMINAL_QUESTION)).toBeNull()
    expect(screen.getByLabelText("Completion code")).toHaveTextContent("DONE42")
    expect(screen.getByRole("heading", { name: /you’re all set/i })).toBeInTheDocument()
  })

  it("posts the terminal usefulness answer and finalizes", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockResolvedValue({ ok: true, error: null })
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()
    // Submit is inert until an option is picked.
    expect(screen.getByRole("button", { name: "Submit" })).toBeDisabled()

    await user.click(screen.getByRole("button", { name: "Not at all" }))
    await user.click(screen.getByRole("button", { name: "Submit" }))

    expect(mockSubmitReaction).toHaveBeenCalledWith("session-1", "not_at_all")
    // Terminal sitting (single): the step holds its finalizing "Submitting" state and a
    // debrief refresh is requested; it collapses only once the refreshed record lands.
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled())
    expect(screen.getByRole("button", { name: "Submitting" })).toBeDisabled()
    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()
  })

  it("keeps the reaction step visible and shows an error when the post fails", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockResolvedValue({ ok: false, error: "Your response couldn’t be saved. Try again." })
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    await user.click(screen.getByRole("button", { name: "Very" }))
    await user.click(screen.getByRole("button", { name: "Submit" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("Your response couldn’t be saved. Try again.")
    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()
  })

  it("recovers from a rejected reaction action (not a typed {ok:false}) so the candidate can retry", async () => {
    const user = userEvent.setup()
    mockSubmitReaction.mockRejectedValueOnce(new Error("network down"))
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    await user.click(screen.getByRole("button", { name: "Very" }))
    await user.click(screen.getByRole("button", { name: "Submit" }))

    // The rejected promise surfaces a retryable error, not a stuck "Submitting" button.
    expect(await screen.findByRole("alert")).toHaveTextContent("Your response couldn’t be saved. Try again.")
    const send = screen.getByRole("button", { name: "Submit" })
    expect(send).toBeEnabled()

    // Retry then succeeds: the step finalizes and requests a debrief refresh.
    mockSubmitReaction.mockResolvedValueOnce({ ok: true, error: null })
    await user.click(send)
    await waitFor(() => expect(mockRefresh).toHaveBeenCalled())
    expect(screen.getByText(TERMINAL_QUESTION)).toBeInTheDocument()
  })

  it("does not render the reaction step when the reaction is already recorded", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({ feedback_reaction_recorded: true })} />)
    expect(screen.queryByText(TERMINAL_QUESTION)).toBeNull()
    expect(screen.queryByRole("button", { name: "Submit" })).toBeNull()
  })

  it("keeps the component's rendered strings free of confidence / recommendation vocabulary", () => {
    const source = readFileSync(appPath("components/candidate/session-feedback-view.tsx"), "utf-8")
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/(^|[^:])\/\/.*$/gm, "$1")
    expect(source).not.toMatch(/confidence/i)
    expect(source).not.toMatch(/\brecommend/i)
    expect(source).not.toMatch(/\bverdict\b/i)
  })

  // The default asks no self-assessment, so the wait card is the one before it existed.
  function pendingSnapshot(
    scoringStage?: ScoringStage | null,
    selfAssessment: SelfAssessmentReadResult | null = SELF_ASSESSMENT_NOT_REQUIRED,
  ): AssessmentDebriefSnapshot {
    return {
      state: "pending",
      selfAssessment,
      debrief: null,
      participantId: null,
      organizationId: null,
      error: "Live feedback is still being prepared.",
      ...(scoringStage === undefined ? {} : { scoringStage }),
    }
  }

  // The live step is whichever step carries `aria-current="step"`; completed and
  // future steps are the ones before / after it.
  function stepperState(): { steps: string[]; live: string | null } {
    const items = screen.getAllByRole("listitem")
    return {
      steps: items.map((item) => item.textContent ?? ""),
      live: items.find((item) => item.getAttribute("aria-current") === "step")?.textContent ?? null,
    }
  }

  it("announces the score-pending state through a live status region and polls, with no animated dots", async () => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)

    const status = screen.getByRole("status")
    expect(status).toHaveAttribute("aria-live", "polite")
    expect(status).toHaveTextContent(/preparing your feedback/i)
    expect(status).toHaveTextContent(
      "Your report opens automatically. Do not refresh the page.",
    )
    expect(status).not.toHaveTextContent(/don’t need to refresh/i)
    expect(status.querySelector(".animate-pulse")).toBeNull()
    expect(screen.queryByText("Thinking…")).toBeNull()

    // The three owner-approved phases, each with its one-line gloss.
    expect(stepperState().steps).toEqual([
      "Evaluatingyour work and how you used the assistant",
      "Summarizingstrengths and ways to improve",
      "Reviewingfinal checks before your report opens",
    ])

    await advancePolls(9000)
    expect(mockRefresh.mock.calls.length).toBeGreaterThanOrEqual(2)
  })

  // Issue #433: each poll's conditional read is the record that changes in the current state.
  it.each([
    ["scores are pending", () => pendingSnapshot("evaluating"), "/api/candidate/session-1/scoring-job"],
  ])("reads the record that changes while %s", async (_case, snapshot, path) => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={snapshot()} />)

    await advancePolls(3000)
    expect(fetch).toHaveBeenCalledExactlyOnceWith(path, expect.objectContaining({ cache: "no-store" }))
  })

  it.each([
    ["summarizing", 1],
    ["reviewing", 2],
  ] as const)("marks the %s step live from the polled job stage", (stage, liveIndex) => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot(stage)} />)

    const { steps, live } = stepperState()
    expect(live).toBe(steps[liveIndex])
    // Only the steps BEFORE the reported one are completed — the check mark is
    // the sole "done" signal, so counting it pins that nothing runs ahead.
    expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(liveIndex)
  })

  it.each([[undefined]])(
    "falls back to the first step when the stage is absent or unknown (%s)",
    (stage) => {
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot(stage)} />)

      const { steps, live } = stepperState()
      expect(live).toBe(steps[0])
      // Nothing is claimed complete when the job did not say so.
      expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(0)
    },
  )

  it("never advances the stepper on elapsed time — only a new polled stage moves it", async () => {
    vi.useFakeTimers()
    const { rerender } = render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)
    const initial = stepperState()

    // Four minutes of polling with the same stage: the live step does not move.
    await advancePolls(4 * 60 * 1000)
    expect(mockRefresh.mock.calls.length).toBeGreaterThanOrEqual(2)
    expect(stepperState().live).toBe(initial.live)
    expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(0)

    // Only a refreshed snapshot carrying a new stage advances it.
    rerender(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("reviewing")} />)
    expect(stepperState().live).toBe(initial.steps[2])
  })

  // L187: the headline and the line under the stepper change at 90 s and 120 s.
  it("changes the headline and adds a line under the stepper at 90 s and 120 s, with the stepper and footer unchanged", () => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)
    const status = screen.getByRole("status")
    const heading = () => within(status).getByRole("heading", { level: 1 })
    const initial = stepperState()
    const footer = "Your report opens automatically. Do not refresh the page."

    act(() => {
      vi.advanceTimersByTime(90_000 - 1)
    })
    expect(heading()).toHaveTextContent(/^Preparing your feedback$/)
    expect(status).not.toHaveTextContent(WAIT_LINE_90)
    expect(status).not.toHaveTextContent(WAIT_LINE_120)

    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(heading()).toHaveTextContent(/^Your reviewers are reading your session$/)
    expect(within(status).getByText(WAIT_LINE_90)).toBeInTheDocument()
    expect(status.textContent?.match(/\b(?:\d+\s*[–-]\s*\d+|two\s+to\s+three)\s+minutes\b/g) ?? []).toHaveLength(1)
    const persistentFooter = within(status).getByText(/Your report opens automatically\. Do not refresh the page\./)
    expect(persistentFooter).not.toHaveTextContent(/\bminutes\b/)
    expect(stepperState().live).toBe(initial.live)

    act(() => {
      vi.advanceTimersByTime(30_000)
    })
    expect(heading()).toHaveTextContent(/^Still writing your feedback$/)
    expect(within(status).getByText(WAIT_LINE_120)).toBeInTheDocument()
    expect(status).not.toHaveTextContent(WAIT_LINE_90)
    expect(stepperState().live).toBe(initial.live)
    expect(screen.queryAllByTestId("scoring-step-done")).toHaveLength(0)
    expect(within(status).getByText(footer)).toBeInTheDocument()
  })

  it("measures the wait on the wall clock, so a throttled tab that polled once still shows the 120 s copy", async () => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)

    // A background tab: the clock runs on while no poll fires.
    vi.setSystemTime(Date.now() + 120_000)
    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(1)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Still writing your feedback$/)
    expect(screen.getByText(WAIT_LINE_120)).toBeInTheDocument()
  })

  it("keeps the 120 s copy when the system clock moves backwards", async () => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)
    await advancePolls(120_000)
    expect(screen.getByText(WAIT_LINE_120)).toBeInTheDocument()

    const polls = mockRefresh.mock.calls.length
    vi.setSystemTime(Date.now() - 100_000)
    await advancePolls(3000)
    expect(mockRefresh.mock.calls.length).toBe(polls + 1)
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Still writing your feedback$/)
    expect(screen.getByText(WAIT_LINE_120)).toBeInTheDocument()
  })

  // Owner decision 2026-09-04: the live step's sign-of-life is a thinking-orbs
  // orb, one per stage. The orb's own label is hidden — the step text carries
  // the meaning — and only the live marker holds one.
  it.each([
    ["summarizing", "Shaping…"],
  ] as const)("draws the %s step's orb", (stage, orbLabel) => {
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot(stage)} />)

    const orbs = container.querySelectorAll("canvas")
    expect(orbs).toHaveLength(1)
    const orb = orbs[0]
    expect(orb.getAttribute("aria-label")).toBe(orbLabel)
    expect(orb).toHaveStyle({ width: "20px", height: "20px" })
    // Hidden from assistive tech, and inside the 22px marker box so the row
    // height does not move.
    expect(orb).toHaveAttribute("aria-hidden", "true")
    const marker = screen.getByTestId("scoring-step-live")
    expect(orb.parentElement).toBe(marker)
    expect(marker).toHaveAttribute("aria-hidden", "true")
    expect(marker.className).toContain("size-[22px]")

    // The retired breath animation is gone from the markup and the stylesheet.
    expect(document.querySelector(".cowork-scoring-step-breath")).toBeNull()
    expect(document.querySelector(".cowork-step-pulse")).toBeNull()
    expect(readFileSync(appPath("app/globals.css"), "utf-8")).not.toContain("cowork-scoring-step-breath")
  })

  it("uses second-person unavailable copy without exposing the session id", () => {
    const { container } = render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={{
          state: "error",
          selfAssessment: null,
          debrief: null,
          participantId: null,
          organizationId: null,
          error: "Your feedback isn’t ready for this session yet.",
        }}
      />,
    )

    expect(screen.getByText("Your feedback isn’t ready for this session yet.")).toBeInTheDocument()
    expect(container).not.toHaveTextContent("abcdef12")
  })

  // L541-2: a retired score is final. The card offers no Refresh and nothing polls.
  it("shows the retired-score card with no Refresh, no polling and no raw code", async () => {
    vi.useFakeTimers()
    const { container } = render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={{
          state: "retired",
          selfAssessment: null,
          debrief: null,
          participantId: null,
          organizationId: null,
          error: "Feedback for this session is no longer available.",
        }}
      />,
    )

    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Feedback for this session is no longer available\.$/)
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.queryByRole("status")).toBeNull()
    expect(container).not.toHaveTextContent(/scoring_protocol|retired/)
    await advancePolls(60_000)
    expect(fetch).not.toHaveBeenCalled()
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it("sends the participant back to the survey tab when there is no redirect url", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({ completion_code: "DONE42", feedback_reaction_recorded: true })}
      />,
    )

    expect(
      screen.getByText(
        "Go back to the survey tab and answer the final questions. That's what confirms you finished.",
      ),
    ).toBeInTheDocument()
    expect(screen.getByLabelText("Completion code")).toHaveTextContent("DONE42")
    expect(
      screen.getByText("If the survey tab is gone, paste this code into the study page instead."),
    ).toBeInTheDocument()
  })

  it("offers only the survey finish action when a redirect is present", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          completion_code: "DONE42",
          completion_redirect_url: "https://connect.cloudresearch.test/return?cc=DONE42",
          feedback_reaction_recorded: true,
        })}
      />,
    )

    const link = screen.getByRole("link", { name: "Finish the survey" })
    expect(link).toHaveAttribute("href", "https://connect.cloudresearch.test/return?cc=DONE42")
    expect(link).toHaveAttribute("target", "_self")
    expect(screen.queryByLabelText("Completion code")).not.toBeInTheDocument()
    expect(screen.queryByText("DONE42")).not.toBeInTheDocument()
    expect(
      screen.queryByText("Return to CloudResearch to confirm your completion."),
    ).not.toBeInTheDocument()
    expect(screen.queryByText("Or paste this code into CloudResearch.")).not.toBeInTheDocument()
    expect(screen.getByRole("heading", { name: "You are all set!" })).toBeInTheDocument()
    expect(
      screen.getByText("Now please return to Qualtrics to complete the survey. Thank you!"),
    ).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: /you’re all set/i })).not.toBeInTheDocument()
    expect(screen.queryByText(/close this tab/i)).not.toBeInTheDocument()
  })

  it("refuses a non-http redirect url and falls back to the code-only block", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          completion_code: "DONE42",
          completion_redirect_url: "javascript:alert(1)",
          feedback_reaction_recorded: true,
        })}
      />,
    )

    expect(screen.queryByRole("link", { name: "Finish the survey" })).not.toBeInTheDocument()
    expect(
      screen.getByText(
        "Go back to the survey tab and answer the final questions. That's what confirms you finished.",
      ),
    ).toBeInTheDocument()
  })

  it("keeps the completion / panel-return surface as the last section, after the report and terminal confirmation", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({ completion_code: "DONE42", feedback_reaction_recorded: true })}
      />,
    )

    const completionCode = screen.getByLabelText("Completion code")
    const terminalHeading = screen.getByRole("heading", { name: /you’re all set/i })
    const lastDimension = screen.getByRole("heading", { level: 2, name: /Diligence/ })

    // Owner placement (2026-08-25): the completion surface trails the whole report
    // and the terminal confirmation, and is the final child of the report section.
    expect(
      lastDimension.compareDocumentPosition(completionCode) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(
      terminalHeading.compareDocumentPosition(completionCode) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    const reportSection = screen.getByTestId("report-overview").closest("section")!
    expect(reportSection.lastElementChild!.contains(completionCode)).toBe(true)
  })

  it("keeps the wait card until 35 min, then shows a contact-facilitator line and stops polling", async () => {
    vi.useFakeTimers()
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={{
          state: "pending",
          selfAssessment: null,
          debrief: null,
          participantId: null,
          organizationId: null,
          error: "Live feedback is still being prepared.",
        }}
      />,
    )

    await advancePolls(35 * 60 * 1000 - 1)
    expect(screen.queryByText(/contact your facilitator/i)).not.toBeInTheDocument()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
    await advancePolls(1)

    expect(screen.getByText(/contact your facilitator/i)).toBeInTheDocument()
    expect(screen.queryByTestId("scoring-step-live")).not.toBeInTheDocument()
    // The timed-out card keeps the first headline and shows no time line.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your feedback$/)
    expect(screen.getByRole("status")).not.toHaveTextContent(WAIT_LINE_120)

    const callsAtCap = mockRefresh.mock.calls.length
    await advancePolls(30000)
    expect(mockRefresh.mock.calls.length).toBe(callsAtCap)
  })

  // L216: the timed-out wait card is not a dead end.
  it("offers Refresh on the timed-out wait card, and Refresh re-reads the page and restarts the polling", async () => {
    vi.useFakeTimers()
    render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)
    expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument()

    await advancePolls(35 * 60 * 1000)
    const status = screen.getByRole("status")
    expect(status).toHaveTextContent("Your feedback is taking longer than expected to prepare.")
    const callsAtCap = mockRefresh.mock.calls.length

    fireEvent.click(within(status).getByRole("button", { name: "Refresh" }))
    expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 1)
    expect(screen.queryByText(/longer than expected/)).not.toBeInTheDocument()
    expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
    // The wait keeps the phase it reached before the cap.
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Still writing your feedback$/)

    await advancePolls(3000)
    expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 2)
  })

  // Issue #395: a 5xx debrief read is transient, so the view keeps polling and
  // shows the unavailable card only at the polling cap.
  describe("after a 5xx debrief read", () => {
    const UNAVAILABLE_HEADING = "Your feedback isn’t available yet"
    const SERVER_ERROR = "internal_error: Request failed (500)"

    function serverErrorSnapshot(): AssessmentDebriefSnapshot {
      return {
        state: "error",
        selfAssessment: null,
        debrief: null,
        participantId: null,
        organizationId: null,
        error: SERVER_ERROR,
        retryable: true,
      }
    }

    // Issue #433: an unchanged conditional read must not hold the page on a failed load.
    it("refreshes on every retry poll without a conditional read", async () => {
      vi.useFakeTimers()
      vi.mocked(fetch).mockResolvedValue(new Response(null, { status: 304 }))
      render(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)

      await advancePolls(6000)
      expect(fetch).not.toHaveBeenCalled()
      expect(mockRefresh).toHaveBeenCalledTimes(2)
    })

    // No self-assessment read happened, so the stand-in wait card neither asks nor reports a failed read.
    it("shows no self-assessment form or error on the wait card after a 5xx first load", () => {
      render(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)

      expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()
      expect(screen.queryByRole("alert")).not.toBeInTheDocument()
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
      expect(screen.queryByRole("button")).not.toBeInTheDocument()
    })

    it("keeps polling after a 5xx first load and shows the feedback without a click", () => {
      vi.useFakeTimers()
      const { rerender } = render(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()
      expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()

      act(() => {
        vi.advanceTimersByTime(3000)
      })
      expect(mockRefresh).toHaveBeenCalledTimes(1)

      rerender(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)
      expect(screen.getByRole("heading", { level: 1, name: "How you worked with AI" })).toBeInTheDocument()
      act(() => {
        vi.advanceTimersByTime(3000)
      })
      expect(mockRefresh).toHaveBeenCalledTimes(1)
    })

    it("keeps the same wait card through a 5xx poll, and the cap still counts from the first poll", () => {
      vi.useFakeTimers()
      const { rerender } = render(
        <SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("reviewing", SELF_ASSESSMENT_RECORDED)} />,
      )
      act(() => {
        vi.advanceTimersByTime(34 * 60 * 1000)
      })
      const before = stepperState()

      rerender(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)
      expect(stepperState()).toEqual(before)
      expect(screen.getByText("Self-assessment saved")).toBeInTheDocument()
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()

      act(() => {
        vi.advanceTimersByTime(60 * 1000)
      })
      expect(screen.getByRole("heading", { name: UNAVAILABLE_HEADING })).toBeInTheDocument()
    })

    it("shows the unavailable card at the cap when every load fails, and Refresh starts a new capped poll", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)

      act(() => {
        vi.advanceTimersByTime(35 * 60 * 1000 - 1)
      })
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()
      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(screen.getByRole("heading", { name: UNAVAILABLE_HEADING })).toBeInTheDocument()
      expect(screen.getByText(SERVER_ERROR)).toBeInTheDocument()
      const callsAtCap = mockRefresh.mock.calls.length
      act(() => {
        vi.advanceTimersByTime(30_000)
      })
      expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap)

      fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
      expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 1)
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()
      act(() => {
        vi.advanceTimersByTime(3000)
      })
      expect(mockRefresh).toHaveBeenCalledTimes(callsAtCap + 2)
    })

    it("keeps a 4xx final: the unavailable card shows at once and nothing polls", () => {
      vi.useFakeTimers()
      render(
        <SessionFeedbackView sessionId="session-1"
          snapshot={{
            state: "error",
            selfAssessment: null,
            debrief: null,
            participantId: null,
            organizationId: null,
            error: "Session mismatch. Reopen the assessment link for this participant.",
          }}
        />,
      )
      expect(screen.getByRole("heading", { name: UNAVAILABLE_HEADING })).toBeInTheDocument()
      act(() => {
        vi.advanceTimersByTime(30_000)
      })
      expect(mockRefresh).not.toHaveBeenCalled()
    })

    it("hides the unavailable card until the cap when a Refresh after a 4xx returns a 5xx", () => {
      vi.useFakeTimers()
      const { rerender } = render(
        <SessionFeedbackView sessionId="session-1"
          snapshot={{
            state: "error",
            selfAssessment: null,
            debrief: null,
            participantId: null,
            organizationId: null,
            error: "Session mismatch. Reopen the assessment link for this participant.",
          }}
        />,
      )
      fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
      expect(mockRefresh).toHaveBeenCalledTimes(1)

      rerender(<SessionFeedbackView sessionId="session-1" snapshot={serverErrorSnapshot()} />)
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()
      expect(screen.getByTestId("scoring-step-live")).toBeInTheDocument()

      act(() => {
        vi.advanceTimersByTime(35 * 60 * 1000 - 1)
      })
      expect(screen.queryByRole("heading", { name: UNAVAILABLE_HEADING })).not.toBeInTheDocument()
      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(screen.getByRole("heading", { name: UNAVAILABLE_HEADING })).toBeInTheDocument()
      expect(screen.getByText(SERVER_ERROR)).toBeInTheDocument()
    })
  })

  describe("self-assessment in the wait card", () => {
    const RATE_FOOTER = "Your report opens after you rate your work. Do not refresh the page."
    const READY_FOOTER = "Your report opens after you rate your work."
    const LIVE_FOOTER = "Your report opens automatically. Do not refresh the page."
    const READ_FAILED = "Your self-assessment couldn’t be loaded. Refresh and try again."
    const FAILED_READ: SelfAssessmentReadResult = { state: "error" }

    function selfAssessmentSnapshot(): AssessmentDebriefSnapshot {
      return {
        state: "self_assessment",
        selfAssessment: SELF_ASSESSMENT_REQUIRED,
        debrief: null,
        participantId: null,
        organizationId: null,
        error: null,
        scoringStage: null,
      }
    }

    function group(): HTMLElement {
      return screen.getByRole("radiogroup", { name: SELF_ASSESSMENT_QUESTION })
    }

    it("asks for a required self-assessment under the status region while grading runs, and keeps polling", async () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating", SELF_ASSESSMENT_REQUIRED)} />)

      const status = screen.getByRole("status")
      expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your feedback$/)
      expect(stepperState().live).toBe(stepperState().steps[0])
      expect(within(status).getByText(RATE_FOOTER)).toBeInTheDocument()
      expect(status).not.toHaveTextContent(LIVE_FOOTER)
      expect(status).not.toHaveTextContent("Self-assessment saved")
      // The form is in the card, after the status region and outside it.
      expect(status).not.toContainElement(group())
      expect(status.compareDocumentPosition(group()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(status).not.toHaveTextContent("Comments (optional)")
      expect(screen.getByRole("button", { name: "Save self-assessment" })).toBeEnabled()

      await advancePolls(90_000)
      expect(mockRefresh.mock.calls.length).toBeGreaterThanOrEqual(2)
      expect(within(status).getByText(WAIT_LINE_90)).toBeInTheDocument()

      // The report opens only after the save, so the 120 s line is not shown.
      await advancePolls(30_000)
      expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Still writing your feedback$/)
      expect(status).not.toHaveTextContent(WAIT_LINE_120)
      expect(status).not.toHaveTextContent(WAIT_LINE_90)
      expect(within(status).getByText(RATE_FOOTER)).toBeInTheDocument()
    })

    it("shows the saved line above the live footer once the self-assessment is saved, with no form", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("summarizing", SELF_ASSESSMENT_RECORDED)} />)

      const status = screen.getByRole("status")
      const saved = within(status).getByText("Self-assessment saved")
      const footer = within(status).getByText(LIVE_FOOTER)
      expect(saved.compareDocumentPosition(footer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(saved.querySelector("svg")).toHaveAttribute("aria-hidden", "true")
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
      expect(screen.queryByRole("button")).not.toBeInTheDocument()

      act(() => {
        vi.advanceTimersByTime(120_000)
      })
      expect(within(status).getByText(WAIT_LINE_120)).toBeInTheDocument()
    })

    it("keeps today's wait card when no self-assessment is required", () => {
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating")} />)

      expect(within(screen.getByRole("status")).getByText(LIVE_FOOTER)).toBeInTheDocument()
      expect(screen.queryByText("Self-assessment saved")).not.toBeInTheDocument()
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
      expect(screen.queryByRole("button")).not.toBeInTheDocument()
    })

    it("shows the ready card with every step done and See my feedback once grading ended, and does not poll", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={selfAssessmentSnapshot()} />)

      const status = screen.getByRole("status")
      expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Your feedback is ready$/)
      expect(screen.getAllByTestId("scoring-step-done")).toHaveLength(3)
      expect(stepperState().live).toBeNull()
      expect(screen.queryByTestId("scoring-step-live")).not.toBeInTheDocument()
      expect(within(status).getByText(READY_FOOTER)).toBeInTheDocument()
      expect(status).not.toHaveTextContent("Do not refresh the page.")
      expect(status).not.toContainElement(group())
      expect(screen.getByRole("button", { name: "See my feedback" })).toBeEnabled()
      expect(screen.queryByRole("button", { name: "Save self-assessment" })).not.toBeInTheDocument()

      act(() => {
        vi.advanceTimersByTime(130_000)
      })
      expect(mockRefresh).not.toHaveBeenCalled()
      expect(status).not.toHaveTextContent(WAIT_LINE_90)
    })

    it("saves the self-assessment for the route's session and refreshes the page", async () => {
      mockSubmitSelfAssessment.mockResolvedValue({ ok: true, status: SELF_ASSESSMENT_RECORDED, error: null })
      render(<SessionFeedbackView sessionId="session-9" snapshot={selfAssessmentSnapshot()} />)

      fireEvent.click(screen.getByRole("radio", { name: "4" }))
      await act(async () => fireEvent.click(screen.getByRole("button", { name: "See my feedback" })))

      expect(mockSubmitSelfAssessment).toHaveBeenCalledWith("session-9", { rating: 4, comment: null })
      expect(mockRefresh).toHaveBeenCalledOnce()
    })

    it("keeps the form under the timed-out content while the self-assessment is not saved", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating", SELF_ASSESSMENT_REQUIRED)} />)

      act(() => {
        vi.advanceTimersByTime(35 * 60 * 1000)
      })
      const status = screen.getByRole("status")
      expect(status).toHaveTextContent("Your feedback is taking longer than expected to prepare.")
      expect(within(status).getByRole("button", { name: "Refresh" })).toBeInTheDocument()
      expect(status.compareDocumentPosition(group()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
      expect(screen.getByRole("button", { name: "Save self-assessment" })).toBeEnabled()
    })

    it("shows the saved line on the timed-out card once the self-assessment is saved", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating", SELF_ASSESSMENT_RECORDED)} />)

      act(() => {
        vi.advanceTimersByTime(35 * 60 * 1000)
      })
      const status = screen.getByRole("status")
      expect(status).toHaveTextContent("Your feedback is taking longer than expected to prepare.")
      expect(within(status).getByText("Self-assessment saved")).toBeInTheDocument()
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
    })

    // A failed read cannot show whether the candidate already rated, so no card asks again.
    it.each([
      ["while grading runs", () => pendingSnapshot("evaluating", FAILED_READ)],
    ])("shows the error and Refresh, never the form, after a failed self-assessment read %s", (_case, snapshot) => {
      render(<SessionFeedbackView sessionId="session-1" snapshot={snapshot()} />)

      const status = screen.getByRole("status")
      expect(within(status).getByRole("heading", { level: 1 })).toHaveTextContent(/^Preparing your feedback$/)
      expect(screen.getByRole("alert")).toHaveTextContent(READ_FAILED)
      expect(status).not.toContainElement(screen.getByRole("alert"))
      expect(status).not.toHaveTextContent("Do not refresh the page.")
      expect(status).not.toHaveTextContent("Self-assessment saved")
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
      expect(screen.queryByRole("button", { name: "Save self-assessment" })).not.toBeInTheDocument()

      fireEvent.click(screen.getByRole("button", { name: "Refresh" }))
      expect(mockRefresh).toHaveBeenCalledOnce()
    })

    it("keeps one focused Refresh when a failed self-assessment read reaches the polling cap", () => {
      vi.useFakeTimers()
      render(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating", FAILED_READ)} />)
      const refresh = screen.getByRole("button", { name: "Refresh" })
      refresh.focus()

      act(() => {
        vi.advanceTimersByTime(35 * 60 * 1000)
      })
      expect(screen.getByRole("status")).toHaveTextContent("Your feedback is taking longer than expected to prepare.")
      expect(screen.getByRole("alert")).toHaveTextContent(READ_FAILED)
      expect(screen.getAllByRole("button", { name: "Refresh" })).toHaveLength(1)
      expect(screen.getByRole("button", { name: "Refresh" })).toBe(refresh)
      expect(refresh).toHaveFocus()
      expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument()
    })

    it("keeps a choice and a comment across the polls and the move to the ready card", async () => {
      vi.useFakeTimers()
      const { rerender } = render(
        <SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("evaluating", SELF_ASSESSMENT_REQUIRED)} />,
      )
      fireEvent.click(screen.getByRole("radio", { name: "2" }))
      fireEvent.change(screen.getByRole("textbox", { name: "Comments (optional)" }), {
        target: { value: "I skipped the second check." },
      })

      await advancePolls(3000)
      expect(mockRefresh).toHaveBeenCalledOnce()
      rerender(<SessionFeedbackView sessionId="session-1" snapshot={pendingSnapshot("reviewing", SELF_ASSESSMENT_REQUIRED)} />)
      expect(stepperState().live).toBe(stepperState().steps[2])
      expect(screen.getByRole("radio", { name: "2" })).toHaveAttribute("aria-checked", "true")
      expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveValue("I skipped the second check.")

      rerender(<SessionFeedbackView sessionId="session-1" snapshot={selfAssessmentSnapshot()} />)
      expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent(/^Your feedback is ready$/)
      expect(screen.getByRole("radio", { name: "2" })).toHaveAttribute("aria-checked", "true")
      expect(screen.getByRole("textbox", { name: "Comments (optional)" })).toHaveValue("I skipped the second check.")
      expect(screen.getByRole("button", { name: "See my feedback" })).toBeEnabled()
    })
  })

  // L217: the hand-off states the Task 1 session's time limit, never an assumed one.
  it.each([
    [45, "Next: a second task. New scenario, same 45 minutes. The clock starts when you begin."],
    [null, "Next: a second task. New scenario."],
  ])("states a %s-minute limit in the Task 2 hand-off as the session sets it", (timeLimitMinutes, sentence) => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={withDebrief({
          attempt_index: 1,
          attempt_role: "baseline_evidence",
          next_attempt_start_url: "/assessment/start?token=task-2-token",
          feedback_reaction_recorded: true,
        })}
        timeLimitMinutes={timeLimitMinutes}
      />,
    )

    expect(screen.getByText(/^Next: a second task\./).textContent).toBe(sentence)
  })
})

describe("SessionFeedbackView feedback display report (C7)", () => {
  const fetchMock = vi.fn()

  beforeEach(() => {
    fetchMock.mockReset()
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    vi.stubGlobal("fetch", fetchMock)
  })

  afterEach(() => {
    vi.unstubAllGlobals()
  })

  function displayPosts() {
    return fetchMock.mock.calls.map(([url, init]) => ({
      url: url as string,
      body: JSON.parse((init as RequestInit).body as string) as unknown,
    }))
  }

  it("posts displayed exactly once when the served feedback renders, across refreshes", () => {
    const snapshot = withDebrief({ feedback_instance_id: "instance-1" })
    const { rerender } = render(<SessionFeedbackView sessionId="session-1" snapshot={snapshot} />)
    rerender(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({ feedback_instance_id: "instance-1" })} />)

    expect(displayPosts()).toEqual([
      {
        url: "/api/candidate/session-1/feedback-instance/instance-1/displayed",
        body: { outcome: "displayed" },
      },
    ])
  })

  it("posts nothing while scoring is pending or when no feedback was served", () => {
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={{ state: "pending", selfAssessment: null, debrief: null, participantId: null, organizationId: null, error: null }}
      />,
    )
    render(
      <SessionFeedbackView sessionId="session-1"
        snapshot={{ state: "withheld", selfAssessment: null, debrief: null, participantId: null, organizationId: null, error: null }}
      />,
    )
    render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)

    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("posts the failed outcome when served feedback has no dimension card to render", () => {
    render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({ feedback_instance_id: "instance-1", fluency_sections: [] })} />)

    expect(displayPosts()).toEqual([
      {
        url: "/api/candidate/session-1/feedback-instance/instance-1/displayed",
        body: { outcome: "failed", failure_code: "content_missing" },
      },
    ])
  })

  it("leaves the report unchanged when the display post rejects", async () => {
    fetchMock.mockRejectedValue(new TypeError("network down"))
    const { container } = render(<SessionFeedbackView sessionId="session-1" snapshot={readySnapshot()} />)
    const before = container.textContent
    const reported = render(<SessionFeedbackView sessionId="session-1" snapshot={withDebrief({ feedback_instance_id: "instance-1" })} />)

    await waitFor(() => expect(fetchMock).toHaveBeenCalledOnce())
    await act(async () => {})

    expect(reported.container.textContent).toBe(before)
    expect(within(reported.container).queryByRole("alert")).not.toBeInTheDocument()
  })
})
