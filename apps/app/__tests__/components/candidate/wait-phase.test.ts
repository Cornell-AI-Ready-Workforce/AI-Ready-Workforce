import { describe, expect, it } from "vitest"

import { selfAssessmentWait } from "@/components/candidate/wait-phase"

describe("selfAssessmentWait", () => {
  // An API that predates the self-assessment sends no field; the page must not throw.
  it("asks for the self-assessment when the status has no self-assessment field", () => {
    expect(selfAssessmentWait(undefined)).toBe("rate")
  })

  it("does not ask an already-rated candidate to rate again after a failed read", () => {
    const failedRead = { state: "error" as const }
    expect(selfAssessmentWait(failedRead)).toBe("error")
    expect(selfAssessmentWait(null)).toBe("error")
  })
})
