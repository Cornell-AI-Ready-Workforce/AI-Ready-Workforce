import type { StepsChat } from "@/components/candidate/steps-report-layout"
import type { AssessmentDebrief } from "@/lib/aiw/types"

// The overall averages these four dimensions.
const FOUR_D_KEYS = new Set(["delegation", "description", "discernment", "diligence"])

export function fourDSections<T extends { key: string }>(sections: T[]): T[] {
  return sections.filter((section) => FOUR_D_KEYS.has(section.key))
}

// A scoring unit may score a subset of the four (L760); its report has no
// overall score, so no score box and no Overview link.
export function hasOverallScore(sections: { key: string }[]): boolean {
  return fourDSections(sections).length === FOUR_D_KEYS.size
}

// Arm 3 on Task 1 (L532) and on a one-task session (L574). The chat is
// available while the backend keeps it open, until Task 2 launches or, on one
// task, until the usefulness answer is saved.
export function stepsChatFor(debrief: AssessmentDebrief, ended: boolean): StepsChat | null {
  const oneTask = debrief.attempt_role === "single"
  const chatReport = debrief.attempt_role === "baseline_evidence" || oneTask
  if (!chatReport || debrief.feedback_condition !== "ai_feedback_chat") return null
  return {
    sessionId: debrief.session_id,
    sections: debrief.fluency_sections,
    available: debrief.feedback_chat?.available === true && !ended,
    oneTask,
  }
}
