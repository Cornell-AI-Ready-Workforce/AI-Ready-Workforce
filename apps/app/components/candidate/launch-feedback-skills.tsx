import type { ReactNode } from "react"

import type { components } from "@/lib/aiw/api-schema"

export type ScoringDimensions = components["schemas"]["SessionDetail"]["scoring_dimensions"]
type ScoringDimension = NonNullable<ScoringDimensions>[number]

const STRONG = "block text-[17px] font-semibold text-[var(--color-heading)]"

// The launch page's skill lines, in framework order.
const SKILL_LINES: readonly { key: ScoringDimension; line: ReactNode }[] = [
  { key: "delegation", line: <><strong className={STRONG}>Delegation:</strong> Decide wisely what to ask AI to do, what to do yourself, and when to take back control.</> },
  { key: "description", line: <><strong className={STRONG}>Description:</strong> Give the AI clear context, goals, constraints, and feedback so it can help effectively.</> },
  { key: "discernment", line: <><strong className={STRONG}>Discernment:</strong> Critically judge whether the AI’s responses are accurate, useful, and appropriate for the task.</> },
  { key: "diligence", line: <><strong className={STRONG}>Diligence:</strong> Verify, refine, and improve the AI’s work rather than accepting it at face value.</> },
]

const SKILL_COUNT = ["one skill", "two skills", "three skills"] as const

// Owner's pick (L767): a task scored on fewer than four skills names how many
// and lists only those. Four skills, or no list on record, keep the full text.
function feedbackLead(count: number): string {
  if (count === 0 || count >= SKILL_LINES.length) {
    return "Feedback covers the quality of your deliverable and how you work with the AI assistant. We evaluate this using the 4D AI-fluency framework, which covers the following skills related to working with AI:"
  }
  return `Feedback covers how you work with the AI assistant. This task looks at ${SKILL_COUNT[count - 1]} from the 4D AI-fluency framework:`
}

export function LaunchFeedbackSkills({ scoringDimensions }: { scoringDimensions: ScoringDimensions | undefined }) {
  const scored = new Set(scoringDimensions ?? [])
  const shown = SKILL_LINES.filter((skill) => scored.size === 0 || scored.has(skill.key))
  return (
    <div className="flex flex-col gap-5 border-t border-[var(--color-border-default)] pt-7 text-[17px] leading-[1.6] text-[var(--color-label)] lg:col-span-2">
      <p>{feedbackLead(scored.size === 0 ? 0 : shown.length)}</p>
      <div className="grid gap-x-8 gap-y-4 sm:grid-cols-2 lg:grid-flow-col lg:auto-cols-fr lg:grid-cols-none">
        {shown.map((skill) => <p key={skill.key} className="text-[16px] leading-[1.55]">{skill.line}</p>)}
      </div>
    </div>
  )
}
