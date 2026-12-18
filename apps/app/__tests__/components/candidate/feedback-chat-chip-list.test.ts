import { describe, expect, it } from "vitest"

import { feedbackChatChips, lossChipLabel } from "@/components/candidate/feedback-chat-chip-list"

const NEXT_TIME = "What can I try to score better next time?"
const HELP = "Help me understand this feedback"

const skill = (label: string, score: number | null, score_out_of_5: number | null) => ({ label, score, score_out_of_5 })

describe("the middle chat chip", () => {
  it("names the lowest skill of a four-skill report when it scored below 5 of 5", () => {
    const label = lossChipLabel([
      skill("Delegation", 1, 5),
      skill("Description", 0.8, 4),
      skill("Discernment", 0.6, 3),
      skill("Diligence", 1, 5),
    ])
    expect(feedbackChatChips(label, false)).toEqual([NEXT_TIME, "Why did I lose points on Discernment?", HELP])
  })

  it("is left out when every skill of a four-skill report scored 5 of 5, and the other two chips stay", () => {
    const label = lossChipLabel([skill("Delegation", 1, 5), skill("Description", 1, 5), skill("Discernment", 1, 5), skill("Diligence", 1, 5)])
    expect(label).toBeNull()
    expect(feedbackChatChips(label, false)).toEqual([NEXT_TIME, HELP])
  })

  it("is left out when the one skill of a practice report scored 5 of 5", () => {
    expect(lossChipLabel([skill("Description", 1, 5)])).toBeNull()
  })

  it("reads the shown whole score: an exact score that rounds to 5 of 5 leaves the chip out", () => {
    expect(lossChipLabel([skill("Diligence", 0.96, 5)])).toBeNull()
  })

  it("falls back to the exact score when the shown score is missing", () => {
    expect(lossChipLabel([skill("Diligence", 0.9, null)])).toBe("Diligence")
    expect(lossChipLabel([skill("Diligence", 1, null)])).toBeNull()
  })

  it("keeps the first skill on a tie", () => {
    expect(lossChipLabel([skill("Delegation", 0.6, 3), skill("Description", 0.6, 3)])).toBe("Delegation")
  })
})
