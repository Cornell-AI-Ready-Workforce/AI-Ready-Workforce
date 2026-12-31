"use client"

import { SelfAssessmentForm, SelfAssessmentPart } from "@/components/candidate/self-assessment-form"
import { WaitFilmSlot } from "@/components/candidate/wait-film"
import { STUDY_EXIT_FILM_URL } from "@/components/candidate/wait-film-urls"
import { noteScoreWait } from "@/lib/aiw/page-timings"
import { cn } from "@/lib/utils"

// The self-assessment of a study run that ends without a report. The score wait
// card's headline, stepper and footer promise a report, so none of them shows.
// After the save, the refreshed server page redirects to the survey. No report
// opens here, so each commit drops the page's feedback and results timings.
// `onRefresh` is set when the rating read failed: an error and Refresh replace
// the form, because the read cannot show whether the rating was saved.
export function StudyExitSelfAssessment({ sessionId, onRefresh }: { sessionId: string; onRefresh?: () => void }) {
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
          onRefresh ? "gap-4 py-12" : "gap-3 py-3",
        )}
      >
        {onRefresh ? null : (
          <div className="mx-auto w-full max-w-[min(100%,max(300px,calc((100dvh-396px)*1.77778)))] has-[>:empty]:hidden">
            <WaitFilmSlot url={STUDY_EXIT_FILM_URL} />
          </div>
        )}
        <div className="rounded-[var(--radius-card)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] p-8 shadow-[var(--shadow-ambient)]">
          {onRefresh ? (
            // No status region sits above the part here, so its top rule goes.
            <div className="[&>div]:mt-0 [&>div]:border-t-0 [&>div]:pt-0">
              <SelfAssessmentPart sessionId={sessionId} selfAssessment="error" onRefresh={onRefresh} />
            </div>
          ) : (
            <SelfAssessmentForm sessionId={sessionId} ready={false} standalone />
          )}
        </div>
      </section>
    </main>
  )
}
