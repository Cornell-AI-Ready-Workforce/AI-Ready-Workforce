"use client"

import type { ReactNode } from "react"
import { CheckIcon } from "lucide-react"
import { ThinkingOrb, type OrbState } from "thinking-orbs"

import type { ScoringStage } from "@/actions/assessment-runs"
import {
  SELF_ASSESSMENT_READY_FOOTER,
  SELF_ASSESSMENT_READY_HEADLINE,
  SELF_ASSESSMENT_WAIT_FOOTER,
  SelfAssessmentPart,
  SelfAssessmentSaved,
  type SelfAssessmentWait,
} from "@/components/candidate/self-assessment-form"
import type { WaitPhase } from "@/components/candidate/wait-phase"
import { WaitFilm } from "@/components/candidate/wait-film"
import { Button } from "@/components/ui/button"
import { noteScoreWait } from "@/lib/aiw/page-timings"

// Shared by the treatment feedback wait card and the control reflection wait
// card (owner: reuse the same waiting module in both arms, 2026-09-08).

// Owner-approved wait-state stepper (mockup 2026-08-24, Option A). The three
// phases are driven ONLY by the score job's reported stage — never by elapsed
// time — so a stalled job never shows fabricated progress. An absent or
// unrecognized stage leaves the first phase live. `orbState` is the thinking-orbs
// animation the live step's marker draws (owner mapping, 2026-09-04).
const SCORING_STEPS: readonly { stage: ScoringStage; label: string; detail: string; orbState: OrbState }[] = [
  {
    stage: "evaluating",
    label: "Evaluating",
    detail: "your work and how you used the assistant",
    orbState: "connecting",
  },
  { stage: "summarizing", label: "Summarizing", detail: "strengths and ways to improve", orbState: "shaping" },
  {
    stage: "reviewing",
    label: "Reviewing",
    detail: "final checks before your report opens",
    orbState: "solving",
  },
]

// Wait-state stepper. `stage` is the score job's own reported phase; the live
// step is exactly the step it names, and an absent/unknown stage leaves the
// first step live. There is no timer here — advancement happens only when a
// poll returns a new stage. `done` marks every step complete, for a card shown
// after grading ended.
function ScoringStepper({ stage, done = false }: { stage: ScoringStage | null | undefined; done?: boolean }) {
  const liveIndex = done
    ? SCORING_STEPS.length
    : Math.max(
        0,
        SCORING_STEPS.findIndex((step) => step.stage === stage),
      )

  return (
    <ol className="flex flex-col">
      {SCORING_STEPS.map((step, index) => (
        <li
          key={step.stage}
          aria-current={index === liveIndex ? "step" : undefined}
          className="flex items-center gap-3 py-2"
        >
          {index < liveIndex ? (
            <span
              aria-hidden="true"
              data-testid="scoring-step-done"
              className="inline-flex size-[22px] shrink-0 items-center justify-center rounded-full bg-[var(--color-accent)] text-[var(--color-invert)]"
            >
              <CheckIcon className="size-3" strokeWidth={2.5} />
            </span>
          ) : index === liveIndex ? (
            <span
              aria-hidden="true"
              data-testid="scoring-step-live"
              className="inline-flex size-[22px] shrink-0 items-center justify-center"
            >
              <ThinkingOrb state={step.orbState} size={20} theme="auto" aria-hidden="true" />
            </span>
          ) : (
            <span
              aria-hidden="true"
              className="inline-flex size-[22px] shrink-0 rounded-full border-2 border-[var(--color-border-default)]"
            />
          )}
          <span className="flex flex-col">
            <span
              className={
                index === liveIndex
                  ? "text-[16px] leading-[1.35] text-[var(--color-heading)]"
                  : index < liveIndex
                    ? "text-[16px] leading-[1.35] text-[var(--color-body)]"
                    : "text-[16px] leading-[1.35] text-[var(--color-muted)]"
              }
            >
              {step.label}
            </span>
            <span className="text-[14px] leading-[1.35] text-[var(--color-muted)]">{step.detail}</span>
          </span>
        </li>
      ))}
    </ol>
  )
}

// L216: the timed-out wait card's two lines (`children`), then the same Refresh
// as the unavailable screen. `onRefresh` re-reads the page and restarts the
// polling. Without `withRefresh`, the Refresh of the self-assessment error
// below stays the card's one Refresh, so its focus survives the polling cap.
function WaitTimedOut({
  children,
  onRefresh,
  withRefresh,
}: {
  children: ReactNode
  onRefresh: () => void
  withRefresh: boolean
}) {
  return (
    <>
      <div className="flex max-w-prose flex-col gap-1 text-[16px] leading-[1.55] text-[var(--color-body)]">
        {children}
      </div>
      {withRefresh ? (
        <div>
          <Button type="button" variant="neutral" onClick={onRefresh}>
            Refresh
          </Button>
        </div>
      ) : null}
    </>
  )
}

// Each arm's copy for the wait card: the headline and the line under the
// stepper for each wait phase, the footer, and the two timed-out lines.
export interface ScoreWaitCopy {
  headlines: Record<WaitPhase, string>
  waitLines: Record<WaitPhase, string | null>
  footer: string
  timedOutLines: readonly [string, string]
}

// The score wait card. The timed-out card keeps the first headline and no time
// line. The self-assessment form sits in the card under the status region, so
// a choice is not announced as progress. While the form asks during grading,
// the 120 s line is hidden: the page opens only after the save. A failed
// self-assessment read shows an error and Refresh where the form sits, and no
// footer, like the timed-out card; that Refresh is the timed-out card's too.
// Each caller keeps this card at one place in its tree, so a choice in progress
// survives the polls and the move from grading to ready. L711, L712: a scenario
// with a wait film shows it under the stepper while the card waits with no
// question open: not timed out, and the self-assessment saved or not read.
// Every other card has no film and renders as before.
export function ScoreWaitCard({
  copy,
  sessionId,
  stage,
  phase,
  timedOut,
  onRefresh,
  selfAssessment,
  filmName,
}: {
  copy: ScoreWaitCopy
  sessionId: string
  stage: ScoringStage | null | undefined
  phase: WaitPhase
  timedOut: boolean
  onRefresh: () => void
  selfAssessment: SelfAssessmentWait
  filmName: string | null
}) {
  const ready = selfAssessment === "ready"
  const waitLine = ready || (selfAssessment === "rate" && phase === 120) ? null : copy.waitLines[phase]
  const footer =
    selfAssessment === "rate" ? SELF_ASSESSMENT_WAIT_FOOTER : ready ? SELF_ASSESSMENT_READY_FOOTER : copy.footer
  const saved = selfAssessment === "saved" ? <SelfAssessmentSaved /> : null
  return (
    <main
      // Each commit tells the page timings what the wait shows (lib/aiw/page-timings).
      ref={(node) => {
        if (node) noteScoreWait(selfAssessment, timedOut)
      }}
      className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <section className="mx-auto w-full max-w-2xl overflow-x-hidden px-4 py-12 sm:px-8">
        <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 shadow-[var(--shadow-ambient)]">
          <div role="status" aria-live="polite" className="flex flex-col gap-4">
            <h1 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
              {ready ? SELF_ASSESSMENT_READY_HEADLINE : copy.headlines[timedOut ? 0 : phase]}
            </h1>
            {timedOut ? (
              <>
                <WaitTimedOut onRefresh={onRefresh} withRefresh={selfAssessment !== "error"}>
                  <p>{copy.timedOutLines[0]}</p>
                  <p>{copy.timedOutLines[1]}</p>
                </WaitTimedOut>
                {saved}
              </>
            ) : (
              <div className="flex flex-col gap-4">
                <ScoringStepper stage={stage} done={ready} />
                {waitLine ? <p className="text-[16px] leading-[1.55] text-[var(--color-body)]">{waitLine}</p> : null}
                <WaitFilm filmName={filmName} selfAssessment={selfAssessment} />
                {saved}
                {selfAssessment === "error" ? null : (
                  <p className="text-[14px] leading-[1.5] text-[var(--color-muted)]">{footer}</p>
                )}
              </div>
            )}
          </div>
          <SelfAssessmentPart sessionId={sessionId} selfAssessment={selfAssessment} onRefresh={onRefresh} />
        </div>
      </section>
    </main>
  )
}
