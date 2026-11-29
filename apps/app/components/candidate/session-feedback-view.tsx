"use client"

import { useRef, useState } from "react"
import { flushSync } from "react-dom"
import { useRouter } from "next/navigation"
import { ArrowRightIcon } from "lucide-react"

import { launchNextAssessmentAttemptAction, submitFeedbackReactionAction } from "@/actions/assessment-runs"
import type { AssessmentDebriefSnapshot } from "@/actions/assessment-runs"
import { AttemptComparisonChart } from "@/components/candidate/attempt-comparison-chart"
import { beginTask2, nextTaskSentence } from "@/components/candidate/begin-task-2"
import { BeginTask2Gaps, task2Gaps } from "@/components/candidate/begin-task-2-gaps"
import { reportFeedbackDisplayOnce } from "@/components/candidate/feedback-display-report"
import { FeedbackRetired, FeedbackUnavailable } from "@/components/candidate/feedback-unavailable"
import { FeedbackUsefulnessQuestion } from "@/components/candidate/feedback-usefulness-question"
import { stepsChatFor } from "@/components/candidate/card-report"
import { StepsReportLayout, StepsReportSections, StepsReportTop } from "@/components/candidate/steps-report"
import { WAIT_COPY } from "@/components/candidate/feedback-wait-copy"
import { ScoreWaitCard } from "@/components/candidate/scoring-stepper"
import { REACTION_FAILED_ERROR, TerminalReactionStep } from "@/components/candidate/terminal-reaction-step"
import { useScoreWait } from "@/components/candidate/use-score-wait"
import { selfAssessmentWait } from "@/components/candidate/wait-phase"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { SelfReflectionForm, REFLECTION_LEAD, type ReflectionFormState } from "@/components/candidate/self-reflection-form"
import { endResultsTimings } from "@/lib/aiw/page-timings"
import type { FeedbackUsefulness } from "@/lib/aiw/types"

// Workspace-native candidate feedback surface (ADR 0014 D34). It reads the
// candidate-gated debrief (loadAssessmentDebrief → GET /v1/assessment-sessions/
// {id}/debrief), renders the steps_v1 report in the steps report parts (L502),
// and drives the Task 2 hand-off. Its feedback text is writer output and
// verified quotes only, never evaluator free text, and it shows no verdict and
// no model confidence value (DESIGN §7). The writer prompt, not a word filter,
// keeps verdict and confidence language out of that text (L176). The
// score-pending state is a deterministic role="status" region whose stepper
// advances only on the score job's reported stage; only the live step's marker
// animates.

function attemptNumber(attemptRole: string): number | null {
  if (attemptRole === "single") return null
  return attemptRole === "final_memo" ? 2 : 1
}

// Shown once the sitting is final (no further attempt): the staff member self-serves their
// developmental debrief and arranges any deeper conversation off-platform.
const TERMINAL_HEADING = "You’re all set"
const TERMINAL_BODY = "Your feedback is above. You can close this tab when you’re done."
// Study run with a configured survey exit (owner copy, 2026-09-02): the survey
// link below is the only next step, so the close-tab line never renders there.
const SURVEY_EXIT_HEADING = "You are all set!"
const SURVEY_EXIT_BODY = "Now please return to Qualtrics to complete the survey. Thank you!"

// Issue #395: while the polls retry a transient debrief read, the wait card stands in
// when no good snapshot came before it (a first load, or one after an error).
const RETRY_WAIT_SNAPSHOT: AssessmentDebriefSnapshot = {
  state: "pending",
  debrief: null,
  selfAssessment: null,
  participantId: null,
  organizationId: null,
  error: null,
}

const LAUNCH_FAILED_ERROR = "Task 2 could not be launched. Refresh and try again."

const OVERVIEW_LABEL = "Overview"
const OVERVIEW_ANCHOR_ID = "report-overview"
const PROCESS_GROUP_LABEL = "How you worked"

function sectionAnchorId(key: string): string {
  return `report-section-${key}`
}

type Debrief = NonNullable<AssessmentDebriefSnapshot["debrief"]>

// ADR 0026 D103: the Task 1 hand-off. The two reflection boxes, the required
// usefulness question, and one "Begin Task 2" press that records whichever of
// them the server does not already hold, in that order, then launches. There is
// no Submit here — the single action is the whole page's only control.
function BetweenTaskHandoff({
  debrief,
  timeLimitMinutes,
  onTask2Launched,
}: {
  debrief: Debrief
  timeLimitMinutes: number | null
  onTask2Launched?: () => void
}) {
  const router = useRouter()
  const [usefulness, setUsefulness] = useState<FeedbackUsefulness | null>(null)
  const [reactionRecordedHere, setReactionRecordedHere] = useState(false)
  const [nextAttemptState, setNextAttemptState] = useState<{
    status: "idle" | "launching" | "launched" | "error"
    error: string | null
    resumeUrl: string | null
  }>({ status: "idle", error: null, resumeUrl: null })
  const reactionSatisfied = debrief.feedback_reaction_recorded === true || reactionRecordedHere
  const [gapsShown, setGapsShown] = useState(false)
  const firstOptionRef = useRef<HTMLButtonElement>(null)

  function gapsFor(form: ReflectionFormState) {
    return task2Gaps({ shortFields: form.shortFields, questionUnanswered: !reactionSatisfied && usefulness === null })
  }

  // L282: a press with a gap records nothing; it flags every gap and focuses the first.
  function pressBeginTask2(form: ReflectionFormState): void {
    const gaps = gapsFor(form)
    if (gaps.length === 0) {
      void proceedToTask2(form)
      return
    }
    // Commit the question error before focus moves, so the focused option already carries it.
    flushSync(() => setGapsShown(true))
    form.flagShortFields(gaps[0].kind === "box")
    if (gaps[0].kind === "question") firstOptionRef.current?.focus()
  }

  async function proceedToTask2(form: ReflectionFormState): Promise<void> {
    const startUrl = debrief.next_attempt_start_url
    if (!startUrl || nextAttemptState.status === "launching") return
    setNextAttemptState({ status: "launching", error: null, resumeUrl: null })
    // No try/finally: the React Compiler cannot lower a finalizer clause, so the
    // transport failure is caught on the promise instead.
    const done = await beginTask2({
      recordReflection: form.recorded ? null : () => form.onSubmit(),
      recordReaction:
        reactionSatisfied || usefulness === null
          ? null
          : async () => {
              const result = await submitFeedbackReactionAction(debrief.session_id, usefulness)
              if (!result.ok) {
                setNextAttemptState({ status: "error", error: result.error ?? REACTION_FAILED_ERROR, resumeUrl: null })
                return false
              }
              setReactionRecordedHere(true)
              return true
            },
      launch: async () => {
        const result = await launchNextAssessmentAttemptAction(startUrl)
        if (!result.ok || !result.sessionStartUrl) {
          setNextAttemptState({ status: "error", error: result.error ?? LAUNCH_FAILED_ERROR, resumeUrl: null })
          return false
        }
        setNextAttemptState({ status: "launched", error: null, resumeUrl: result.resumeUrl ?? result.sessionStartUrl })
        onTask2Launched?.()
        router.push(result.sessionStartUrl)
        return true
      },
    }).catch(() => {
      setNextAttemptState({ status: "error", error: LAUNCH_FAILED_ERROR, resumeUrl: null })
      return false
    })
    // A failed reflection reports through the form's own error line, so the
    // action returns to idle rather than staying on "Beginning Task 2".
    if (!done) {
      setNextAttemptState((previous) =>
        previous.status === "launching" ? { status: "idle", error: null, resumeUrl: null } : previous,
      )
    }
  }

  return (
    <section id="report-reflection" className="flex scroll-mt-[22px] flex-col gap-4">
      <h2 className="text-[25px] font-medium leading-[1.25] tracking-[-0.012em] text-heading">Reflect on Task 1</h2>
      <p className="max-w-prose text-[17px] leading-[1.5] text-body">{REFLECTION_LEAD}</p>
      <SelfReflectionForm
        sessionId={debrief.session_id}
        recorded={debrief.self_reflection_recorded}
        reflection={debrief.self_reflection ?? null}
      >
        {(form) => <>
          {form.error ? <p role="alert" className="text-[14px] leading-[1.5] text-ruby">{form.error}</p> : null}
          {reactionSatisfied ? null : (
            <FeedbackUsefulnessQuestion
              value={usefulness}
              onValueChange={setUsefulness}
              unanswered={gapsShown && usefulness === null}
              firstOptionRef={firstOptionRef}
            />
          )}
          {debrief.next_attempt_start_url ? (
            // Task 2 is required: no optional / decline / skip framing.
            <div className="flex flex-col gap-4 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] p-8">
              <p className="max-w-prose text-[16px] leading-[1.55] text-[var(--color-body)]">
                {nextTaskSentence(timeLimitMinutes)}
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="primary"
                  disabled={nextAttemptState.status === "launching"}
                  aria-busy={nextAttemptState.status === "launching"}
                  onClick={() => pressBeginTask2(form)}
                >
                  {nextAttemptState.status === "launching" ? "Beginning Task 2" : "Begin Task 2"}
                  <ArrowRightIcon aria-hidden="true" className="size-3.5" />
                </Button>
                {nextAttemptState.resumeUrl ? (
                  <a href={nextAttemptState.resumeUrl} className={buttonVariants({ variant: "neutral" })}>
                    Resume Task 2
                  </a>
                ) : null}
              </div>
              {gapsShown ? <BeginTask2Gaps gaps={gapsFor(form)} /> : null}
              {nextAttemptState.status === "launched" ? (
                <p className="text-[14px] leading-[1.5] text-[var(--color-body)]">
                  Your second task is open. If the browser did not move, use the resume link.
                </p>
              ) : null}
              {nextAttemptState.error ? (
                <p role="alert" className="text-[14px] leading-[1.5] text-[var(--color-ruby)]">
                  {nextAttemptState.error}
                </p>
              ) : null}
            </div>
          ) : null}
        </>}
      </SelfReflectionForm>
    </section>
  )
}

// `timeLimitMinutes` is the Task 1 session's time limit for the hand-off
// sentence; absent or null, the sentence states no time. `sessionId` is the
// route's session: the pending snapshot has no debrief to carry it.
// `filmName` picks the wait card's film (L711, L712): null is no film, and
// undefined is not known in this read, so the wait keeps the last known film.
export function SessionFeedbackView({
  sessionId,
  snapshot: loadedSnapshot,
  timeLimitMinutes = null,
  filmName,
}: {
  sessionId: string
  snapshot: AssessmentDebriefSnapshot
  timeLimitMinutes?: number | null
  filmName?: string | null
}) {
  const router = useRouter()
  // One score-wait owner (cap, phase, #395 retries), shared with /reflection.
  const wait = useScoreWait({
    snapshot: loadedSnapshot,
    timeLimitMinutes,
    filmName,
    error: ["error", "retired"].includes(loadedSnapshot.state),
    retryable: loadedSnapshot.retryable === true,
    waiting: (shown) => shown.state === "pending",
    jobPath: `/api/candidate/${sessionId}/scoring-job`,
  })
  const shown = wait.shown.snapshot
  const snapshot = shown.retryable && !wait.timedOut ? RETRY_WAIT_SNAPSHOT : shown
  // One display report per page load; refreshes re-attach the report ref.
  const displayReportedRef = useRef(false)
  // The chat ends at the Task 2 launch or the one-task Submit (the backend closes it).
  const [chatEnded, setChatEnded] = useState(false)
  // WS19 P-3 (mandatory reaction): an optimistic local flag. It reveals ONLY the
  // attempt-1 transition (whose launch is backend-gated). Terminal surfaces wait for
  // the refreshed props that `handleReactionRecorded` requests — never this flag — so
  // a slow/failed refresh can't surface a stale completion state.

  if (snapshot.state === "retired") return <FeedbackRetired page="feedback" />

  // `self_assessment`: grading ended before the self-assessment was saved. The
  // same card keeps a choice in progress; nothing polls until the save.
  if (snapshot.state === "pending" || snapshot.state === "self_assessment") {
    const ready = snapshot.state === "self_assessment"
    // Null is no read (the #395 retry stand-in), so the card neither asks nor reports a failure.
    const selfAssessment = snapshot.selfAssessment === null ? null : selfAssessmentWait(snapshot.selfAssessment)
    return (
      <ScoreWaitCard
        copy={WAIT_COPY}
        sessionId={sessionId}
        stage={snapshot.scoringStage}
        phase={wait.phase}
        timedOut={!ready && wait.timedOut}
        onRefresh={wait.restart}
        selfAssessment={ready ? "ready" : selfAssessment}
        filmName={wait.filmName}
      />
    )
  }

  if (snapshot.state !== "ready" || !snapshot.debrief) {
    return <FeedbackUnavailable error={snapshot.error} onRefresh={wait.restart} />
  }

  const debrief = snapshot.debrief
  // Authoritative reaction truth from the (possibly just-refreshed) server props:
  // the backend recorded the reaction and minted the completion payload /
  // next-attempt link off the back of it. Terminal surfaces render ONLY from this —
  // never the optimistic local flag — so a slow or failed refresh can never tell a
  // paid participant to leave before their completion code exists.
  const reactionRecordedAuthoritative = debrief.feedback_reaction_recorded === true
  const attempt = attemptNumber(debrief.attempt_role)
  const isBaselineEvidence = debrief.attempt_role === "baseline_evidence"
  const showBonusReminder = isBaselineEvidence && debrief.improvement_bonus
  const stepsChat = stepsChatFor(debrief, chatEnded)
  // Paid-panel return link back to the recruitment platform. Only render it as an
  // anchor when it is an http(s) URL — never a javascript:/data: href from the
  // debrief payload. A valid redirect is the only completion action shown.
  const completionRedirectUrl =
    debrief.completion_redirect_url && /^https?:\/\//i.test(debrief.completion_redirect_url)
      ? debrief.completion_redirect_url
      : null
  // Dual-attempt comparison rows: the union of dimensions scored in either
  // attempt. The chart omits each missing side rather than zero-filling it.
  // Values stay 0–1 here; the chart converts each to the 1–5 scale.
  const sections = debrief.fluency_sections
  const comparisonDimensions = sections.flatMap((section) =>
    section.prior_attempt_score != null || section.score != null
      ? [
          {
            key: section.key,
            label: section.label,
            attempt1: section.prior_attempt_score ?? null,
            attempt2: section.score,
          },
        ]
      : [],
  )
  const hasPriorAttemptScore = sections.some((section) => section.prior_attempt_score != null)

  // C7 trigger: the report root's callback ref runs when the rendered feedback
  // commits to the DOM, so no Effect is needed. Pending and withheld states never
  // mount this root.
  function reportFeedbackDisplayed(node: HTMLElement | null): void {
    if (node) endResultsTimings("feedback", sections.length > 0 ? "ok" : "error")
    reportFeedbackDisplayOnce(node, displayReportedRef, {
      sessionId: debrief.session_id,
      feedbackInstanceId: debrief.feedback_instance_id ?? null,
      hasContent: sections.length > 0,
    })
  }

  function handleReactionRecorded(): void {
    // The refreshed debrief (backend-unlocked completion code/redirect +
    // feedback_reaction_recorded) drives every terminal reveal. Reuses the
    // existing router.refresh path — no new polling.
    setChatEnded(true)
    router.refresh()
  }

  return (
    <main className="min-h-dvh bg-canvas text-heading">
      <StepsReportLayout chat={stepsChat}>
      <section ref={reportFeedbackDisplayed} className="flex min-w-0 flex-col gap-4">
        <StepsReportTop debrief={debrief} task={attempt} overviewId={OVERVIEW_ANCHOR_ID} showBonusReminder={showBonusReminder} />

        {hasPriorAttemptScore && comparisonDimensions.length > 0 ? (
          <AttemptComparisonChart
            dimensions={comparisonDimensions}
            feedbackCondition={debrief.feedback_condition}
          />
        ) : null}

        <StepsReportSections
          debrief={debrief}
          groups={[[PROCESS_GROUP_LABEL, sections]]}
          anchors={{ overview: [OVERVIEW_ANCHOR_ID, OVERVIEW_LABEL], reflection: isBaselineEvidence ? "report-reflection" : null, section: sectionAnchorId }}
        />

        {isBaselineEvidence ? (
          <BetweenTaskHandoff debrief={debrief} timeLimitMinutes={wait.shown.timeLimitMinutes} onTask2Launched={() => setChatEnded(true)} />
        ) : reactionRecordedAuthoritative ? null : (
          <TerminalReactionStep sessionId={debrief.session_id} onRecorded={handleReactionRecorded} />
        )}

        {isBaselineEvidence || !reactionRecordedAuthoritative ? null : (
          // Terminal confirmation for the final (or single) sitting. Gated on the
          // AUTHORITATIVE refreshed record, never the optimistic local flag: "You're
          // all set / close this tab" must not appear while the completion code is
          // still being fetched, or a paid participant could leave before it exists
          // (D88 intent: no path past feedback).
          <div className="flex flex-col gap-2 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] p-8">
            <h2 className="text-[20px] font-medium text-[var(--color-heading)]">
              {completionRedirectUrl ? SURVEY_EXIT_HEADING : TERMINAL_HEADING}
            </h2>
            <p className="max-w-prose text-[16px] leading-[1.55] text-[var(--color-body)]">
              {completionRedirectUrl ? SURVEY_EXIT_BODY : TERMINAL_BODY}
            </p>
          </div>
        )}

        {/* Completion / panel-return surface stays the LAST section on the page
            (owner placement, 2026-08-25): the completion action follows the whole
            report and the terminal confirmation. */}
        {reactionRecordedAuthoritative && completionRedirectUrl ? (
          <a
            href={completionRedirectUrl}
            target="_self"
            className={`w-fit ${buttonVariants({ variant: "primary" })}`}
          >
            Finish the survey
          </a>
        ) : reactionRecordedAuthoritative && debrief.completion_code ? (
          <div className="flex flex-col gap-2 rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] p-4">
            <span className="text-[12px] font-medium uppercase tracking-[0.14em] text-[var(--color-muted)]">
              Completion code
            </span>
            <p className="text-[15px] leading-[1.5] text-[var(--color-body)]">
              Go back to the survey tab and answer the final questions. That&apos;s what confirms you
              finished.
            </p>
            <code
              aria-label="Completion code"
              className="w-fit rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-2 font-mono text-[22px] font-semibold tracking-[0.12em] tabular-nums text-[var(--color-heading)]"
            >
              {debrief.completion_code}
            </code>
            <p className="text-[14px] leading-[1.5] text-[var(--color-muted)]">
              If the survey tab is gone, paste this code into the study page instead.
            </p>
          </div>
        ) : null}
      </section>
      </StepsReportLayout>
    </main>
  )
}
