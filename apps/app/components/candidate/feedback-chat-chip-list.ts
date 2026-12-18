import type { FluencyDimensionSection } from "@/lib/aiw/types"

// Suggestion chips (spec L55); one task has its own first chip (L576). The
// middle chip asks about lost points, so it shows only when a skill lost some.
export function feedbackChatChips(dimensionLabel: string | null, oneTask: boolean): string[] {
  return [
    oneTask ? "What can I do better next time I work with AI?" : "What can I try to score better next time?",
    ...(dimensionLabel ? [`Why did I lose points on ${dimensionLabel}?`] : []),
    "Help me understand this feedback",
  ]
}

export type ChipDimension = Pick<FluencyDimensionSection, "label" | "score" | "score_out_of_5">

// The skill the middle chip names: the lowest-scoring one (exact score first,
// the shown score when the exact one is missing; the first one wins a tie),
// and only when the report shows it below 5 of 5. A skill with no score
// counts as full.
export function lossChipLabel(sections: ChipDimension[]): string | null {
  const rank = (section: ChipDimension) => section.score ?? (section.score_out_of_5 ?? 5) / 5
  let lowest: ChipDimension | null = null
  for (const section of sections) {
    if (!lowest || rank(section) < rank(lowest)) lowest = section
  }
  if (!lowest) return null
  const belowFull = lowest.score_out_of_5 !== null ? lowest.score_out_of_5 < 5 : (lowest.score ?? 1) < 1
  return belowFull ? lowest.label : null
}
