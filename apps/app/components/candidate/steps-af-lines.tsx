import { fourDSections } from "@/components/candidate/card-report"
import type { AssessmentDebrief, FluencyDimensionSection } from "@/lib/aiw/types"

// Each dimension's level change: "Delegation 3 → 4 · Description 4 → 4".
function levelChanges(sections: FluencyDimensionSection[]): string | null {
  const changes = fourDSections(sections).flatMap((section) =>
    section.prior_attempt_score == null || section.score_out_of_5 == null
      ? []
      : [`${section.label} ${Math.round(section.prior_attempt_score * 5)} → ${section.score_out_of_5}`],
  )
  return changes.length > 0 ? changes.join(" · ") : null
}

// steps-report.tsx's lineClass and detailClass, repeated here because that
// file is at its size baseline.
const LINE_CLASS = "text-[14px] leading-[1.5] text-[var(--color-label)]"
const DETAIL_CLASS = "text-[14px] leading-[1.5] text-[var(--color-body)]"

// L505, L533: under the change line of a ready Adaptive Flexibility card, each
// dimension's level change, then the backend's sentence on the steps that went
// from no in Task 1 to yes in Task 2 (null when none did).
export function StepsAfLines({ debrief }: { debrief: AssessmentDebrief }) {
  const adaptive = debrief.adaptive_flexibility_v3
  if (adaptive?.status !== "ready") return null
  const changes = levelChanges(debrief.fluency_sections)
  return (
    <>
      {changes ? <p className={DETAIL_CLASS}>{changes}</p> : null}
      {adaptive.steps_line ? <p className={LINE_CLASS}>{adaptive.steps_line}</p> : null}
    </>
  )
}
