"use client"

import { SelfAssessmentForm, SelfAssessmentPart } from "@/components/candidate/self-assessment-form"
import { WaitFilmSlot } from "@/components/candidate/wait-film"
import { STUDY_EXIT_FILM_URL } from "@/components/candidate/wait-film-urls"
import { buttonVariants } from "@/components/ui/button-variants"
import { noteScoreWait } from "@/lib/aiw/page-timings"
import { cn } from "@/lib/utils"

interface StudyResult {
  url: string
  score?: number | null
  pending: boolean
  timedOut: boolean
}

function StudyScore({ result }: { result: StudyResult }) {
  if (result.pending && !result.timedOut) {
    return <h1 aria-live="polite" className="text-center text-xl font-medium">Preparing your overall score</h1>
  }
  return (
    <div className="flex flex-col items-center gap-5" aria-live="polite">
      {result.score != null ? (
        <>
          <h1 className="text-xl font-medium">Overall score</h1>
          <p className="text-lg text-[var(--color-body)]">
            <span className="text-[56px] font-[var(--aiw-heading-weight)] leading-none tabular-nums text-[var(--color-accent)]">
              {result.score}
            </span>/5
          </p>
        </>
      ) : (
        <p role="alert">{result.pending ? "Your score is taking longer than expected to prepare." : "Scoring failed."}</p>
      )}
      <a className={buttonVariants({ variant: "primary", size: "lg" })} href={result.url}>Continue to survey</a>
    </div>
  )
}

// Keep the same film mounted while waiting. There is never a report or a feedback impression.
export function StudyExitSelfAssessment({ sessionId, onRefresh, result }: {
  sessionId: string
  onRefresh?: () => void
  result?: StudyResult
}) {
  const showFilm = !onRefresh && (!result || (result.pending && !result.timedOut))
  return (
    <main
      ref={(node) => {
        if (node) noteScoreWait("ready", false)
      }}
      className="min-h-dvh bg-[var(--color-canvas)] text-[var(--color-heading)]"
    >
      <section
        className={cn(
          "mx-auto flex w-full max-w-2xl flex-col overflow-x-hidden px-4 sm:px-8",
          showFilm ? "gap-3 py-3" : "gap-4 py-12",
        )}
      >
        {showFilm ? (
          <div className="mx-auto w-full max-w-[min(100%,max(300px,calc((100dvh-396px)*1.77778)))] has-[>:empty]:hidden">
            <WaitFilmSlot url={STUDY_EXIT_FILM_URL} />
          </div>
        ) : null}
        <div className="rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 shadow-[var(--shadow-ambient)]">
          {onRefresh ? (
            // No status region sits above the part here, so its top rule goes.
            <div className="[&>div]:mt-0 [&>div]:border-t-0 [&>div]:pt-0">
              <SelfAssessmentPart sessionId={sessionId} selfAssessment="error" onRefresh={onRefresh} />
            </div>
          ) : result ? (
            <StudyScore result={result} />
          ) : (
            <SelfAssessmentForm sessionId={sessionId} ready={false} standalone />
          )}
        </div>
      </section>
    </main>
  )
}
