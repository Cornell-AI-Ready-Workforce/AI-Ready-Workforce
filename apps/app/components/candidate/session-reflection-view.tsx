"use client"

import { useRef, useState } from "react"
import { flushSync } from "react-dom"
import { useRouter } from "next/navigation"
import { ArrowRightIcon } from "lucide-react"

import { launchNextAssessmentAttemptAction, submitFeedbackReactionAction } from "@/actions/assessment-runs"
import type { SelfReflectionSnapshot } from "@/actions/assessment-runs"
import { beginTask2, nextTaskSentence } from "@/components/candidate/begin-task-2"
import { BeginTask2Gaps, task2Gaps } from "@/components/candidate/begin-task-2-gaps"
import { FeedbackRetired } from "@/components/candidate/feedback-unavailable"
import { FeedbackUsefulnessQuestion } from "@/components/candidate/feedback-usefulness-question"
import { StepsReportLayout } from "@/components/candidate/steps-report-layout"
import { StepsReflectionIntro } from "@/components/candidate/steps-report"
import { ScoreWaitCard, type ScoreWaitCopy } from "@/components/candidate/scoring-stepper"
import { useScoreWait, type ScoreWait } from "@/components/candidate/use-score-wait"
import { reflectionScorePending, selfAssessmentWait, type WaitPhase } from "@/components/candidate/wait-phase"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { endResultsTimings } from "@/lib/aiw/page-timings"
import type { FeedbackUsefulness, SelfReflectionStatus } from "@/lib/aiw/types"

import { SelfReflectionForm, REFLECTION_LEAD, type ReflectionFormState } from "@/components/candidate/self-reflection-form"

// Control-arm Task 1 reflection. It always shows the overall score (the score
// box every arm shares); the bonus flag gates only the reminder.

const LAUNCH_FAILED_ERROR = "Task 2 could not be launched. Refresh and try again."
const REACTION_FAILED_ERROR = "Your response couldn’t be saved. Try again."
// ADR 0026 D103: the control page invites the dimensions instead of asking for
// one answer per dimension.
const DIMENSION_CARD_LEAD = "If you like, you can use these AI fluency dimensions in your reflection below."

// L213: the reflection wait card uses the feedback card's L187 timing, with
// this page's nouns.
const WAIT_HEADLINES: Record<WaitPhase, string> = {
  0: "Preparing your overall score",
  90: "Your reviewers are reading your session",
  120: "Still scoring your work",
}
const WAIT_LINES: Record<WaitPhase, string | null> = {
  0: null,
  90: "Still working. Most scores take two to three minutes.",
  120: "Almost there. Your reflection opens on its own.",
}

// The score-pending wait card.
const WAIT_COPY: ScoreWaitCopy = {
  headlines: WAIT_HEADLINES,
  waitLines: WAIT_LINES,
  footer: "Your reflection opens automatically when this finishes. Do not refresh the page.",
  timedOutLines: [
    "Your score is taking longer than expected to prepare.",
    "Please contact your facilitator if it doesn’t appear shortly.",
  ],
}

function ReflectionForm({
  status,
  timeLimitMinutes,
  wait,
  filmName,
}: {
  status: SelfReflectionStatus
  timeLimitMinutes: number | null
  wait: Pick<ScoreWait<unknown>, "phase" | "timedOut" | "restart">
  filmName: string | null
}) {
  const router = useRouter()
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [launch, setLaunch] = useState<{ resumeUrl: string } | null>(null)
  const [usefulness, setUsefulness] = useState<FeedbackUsefulness | null>(null)
  const [reactionRecordedHere, setReactionRecordedHere] = useState(false)
  const reactionRecorded = status.feedback_reaction_recorded || reactionRecordedHere
  const inFlightRef = useRef(false)
  const [gapsShown, setGapsShown] = useState(false)
  const scoreErrorRef = useRef<HTMLParagraphElement>(null)
  const firstOptionRef = useRef<HTMLButtonElement>(null)

  function gapsFor(form: ReflectionFormState) {
    return task2Gaps({
      scoreGate: status.improvement_bonus && status.score_state !== "ready",
      shortFields: form.shortFields,
      questionUnanswered: !reactionRecorded && usefulness === null,
    })
  }

  // L282: a press with a gap records nothing; it flags every gap and focuses the first.
  function pressBeginTask2(form: ReflectionFormState): void {
    const gaps = gapsFor(form)
    if (gaps.length === 0) {
      void proceed(form)
      return
    }
    // Commit the question error before focus moves, so the focused option already carries it.
    flushSync(() => setGapsShown(true))
    form.flagShortFields(gaps[0].kind === "box")
    if (gaps[0].kind === "score") scoreErrorRef.current?.focus()
    if (gaps[0].kind === "question") firstOptionRef.current?.focus()
  }

  async function proceed(form: ReflectionFormState): Promise<void> {
    if (inFlightRef.current) return
    inFlightRef.current = true
    setWorking(true)
    setError(null)
    // No try/finally: the React Compiler cannot lower a finalizer clause, so the
    // transport failure is caught on the promise instead.
    await beginTask2({
      recordReflection: form.recorded ? null : () => form.onSubmit(),
      recordReaction:
        reactionRecorded || usefulness === null
          ? null
          : async () => {
              const result = await submitFeedbackReactionAction(status.session_id, usefulness)
              if (!result.ok) {
                setError(result.error ?? REACTION_FAILED_ERROR)
                return false
              }
              setReactionRecordedHere(true)
              return true
            },
      launch: async (recorded) => {
        // The POST's canonical status carries the freshly minted Task 2 link;
        // the prop the page loaded with can be stale.
        const canonical = recorded ?? form.recordedStatus
        const startUrl = canonical ? canonical.next_attempt_start_url : status.next_attempt_start_url
        if (!startUrl) {
          setError(LAUNCH_FAILED_ERROR)
          return false
        }
        const launched = await launchNextAssessmentAttemptAction(startUrl)
        if (!launched.ok || !launched.sessionStartUrl) {
          setError(launched.error ?? LAUNCH_FAILED_ERROR)
          return false
        }
        setLaunch({ resumeUrl: launched.resumeUrl ?? launched.sessionStartUrl })
        router.push(launched.sessionStartUrl)
        return true
      },
    }).catch(() => {
      setError(LAUNCH_FAILED_ERROR)
      return false
    })
    inFlightRef.current = false
    setWorking(false)
  }

  const scorePending = reflectionScorePending(status)
  const selfAssessment = selfAssessmentWait(status.self_assessment)
  if (scorePending || selfAssessment === "rate") {
    // The reflection opens only once the Task 1 overall score exists, so both
    // arms see their score before writing (owner decision 2026-09-08). The
    // self-assessment comes first: the server withholds the score until it is
    // saved. A score that is no longer pending keeps the same card, so a choice
    // in progress carries over.
    return (
      <ScoreWaitCard
        copy={WAIT_COPY}
        sessionId={status.session_id}
        stage={status.score_stage}
        phase={wait.phase}
        timedOut={scorePending && wait.timedOut}
        onRefresh={wait.restart}
        selfAssessment={scorePending ? selfAssessment : "ready"}
        filmName={filmName}
      />
    )
  }

  // The reflection's first commit shows the Task 1 score, which ends the
  // results timing (lib/aiw/page-timings).
  return (
    <main
      ref={(node) => {
        if (node) endResultsTimings("results", status.score_state === "failed" ? "error" : "ok")
      }}
      className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <StepsReportLayout>
      <section className="flex min-w-0 flex-col gap-4">
        <StepsReflectionIntro status={status} lead={REFLECTION_LEAD} definitionsLead={DIMENSION_CARD_LEAD} scoreErrorRef={scoreErrorRef} />

        <SelfReflectionForm
          sessionId={status.session_id}
          recorded={status.recorded}
          reflection={status.reflection}
        >
          {(form) => <>
            {reactionRecorded ? null : (
              <FeedbackUsefulnessQuestion
                value={usefulness}
                onValueChange={setUsefulness}
                unanswered={gapsShown && usefulness === null}
                firstOptionRef={firstOptionRef}
              />
            )}
            <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] px-6 py-5">
              <p className="max-w-prose text-[16px] leading-[1.55] text-[var(--color-body)]">
                {nextTaskSentence(timeLimitMinutes)}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="primary"
                  disabled={working || form.working}
                  aria-busy={working || form.working}
                  onClick={() => pressBeginTask2(form)}
                >
                  {working ? "Beginning Task 2" : form.working ? "Saving reflection" : "Begin Task 2"}
                  <ArrowRightIcon aria-hidden="true" className="size-3.5" />
                </Button>
                {launch ? (
                  <a href={launch.resumeUrl} className={buttonVariants({ variant: "neutral" })}>
                    Resume Task 2
                  </a>
                ) : null}
              </div>
              {gapsShown ? <BeginTask2Gaps gaps={gapsFor(form)} /> : null}
              {launch ? (
                <p className="text-[14px] leading-[1.5] text-[var(--color-body)]">
                  Your second task is open. If the browser did not move, use the resume link.
                </p>
              ) : null}
              {error || form.error ? (
                <p role="alert" className="text-[14px] leading-[1.5] text-[var(--color-ruby)]">
                  {error ?? form.error}
                </p>
              ) : null}
            </div>
          </>}
        </SelfReflectionForm>
      </section>
      </StepsReportLayout>
    </main>
  )
}

// `timeLimitMinutes` is the Task 1 session's time limit for the hand-off
// sentence; absent or null, the sentence states no time. `filmName` picks
// the wait card's film (L711, L712): null is no film, and undefined is not
// known in this read, so the wait keeps the last known film.
export function SessionReflectionView({
  snapshot: loadedSnapshot,
  timeLimitMinutes = null,
  filmName,
}: {
  snapshot: SelfReflectionSnapshot
  timeLimitMinutes?: number | null
  filmName?: string | null
}) {
  // The score wait (polling cap, wait phase, #395 retries) has one owner, shared with
  // /feedback. It sits above the error card, so the form and its draft stay through a
  // transient read and Refresh keeps the reached phase.
  const loadedStatus = loadedSnapshot.status
  const wait = useScoreWait({
    snapshot: loadedSnapshot,
    timeLimitMinutes,
    filmName,
    error: ["error", "retired"].includes(loadedSnapshot.state),
    retryable: loadedSnapshot.retryable === true,
    waiting: (shown) => shown.status !== null && reflectionScorePending(shown.status),
    jobPath: loadedStatus ? `/api/candidate/${loadedStatus.session_id}/scoring-job` : null,
  })
  const snapshot = wait.shown.snapshot

  // A transient first read: the wait card stands in while the polls retry it.
  if (snapshot.retryable && !wait.timedOut) {
    return (
      <ScoreWaitCard
        copy={WAIT_COPY}
        sessionId={snapshot.sessionId}
        stage={null}
        phase={wait.phase}
        timedOut={false}
        onRefresh={wait.restart}
        selfAssessment={null}
        filmName={wait.filmName}
      />
    )
  }
  if (snapshot.state === "retired") return <FeedbackRetired page="results" />
  if (snapshot.state !== "ready" || !snapshot.status) {
    return (
      <main
        ref={(node) => {
          if (node) endResultsTimings("results", "error")
        }}
        className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
      >
        <section className="mx-auto w-full max-w-2xl overflow-x-hidden px-4 py-12 sm:px-8">
          <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] p-8 shadow-[var(--shadow-ambient)]">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="ruby">Unavailable</Badge>
            </div>
            <h1 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-[var(--color-heading)]">
              This step isn’t available yet
            </h1>
            <p className="max-w-prose break-words text-[16px] leading-[1.55] text-[var(--color-body)]">
              {snapshot.error ?? "This step isn’t ready for this session yet."}
            </p>
            <div>
              <Button type="button" variant="neutral" onClick={wait.restart}>
                Refresh
              </Button>
            </div>
          </div>
        </section>
      </main>
    )
  }

  return (
    <ReflectionForm
      status={snapshot.status}
      timeLimitMinutes={wait.shown.timeLimitMinutes}
      wait={wait}
      filmName={wait.filmName}
    />
  )
}
