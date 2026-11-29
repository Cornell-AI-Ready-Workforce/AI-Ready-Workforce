import { describe, expect, it } from "vitest"

import { dimensionDefinition, humanizeKey } from "@/lib/dimension-labels"

describe("humanizeKey", () => {
  it("uppercases known acronyms instead of title-casing them blindly", () => {
    expect(humanizeKey("data_qa")).toBe("Data QA")
    expect(humanizeKey("human_ai_collaboration")).toBe("Human AI Collaboration")
    expect(humanizeKey("sql_query_run")).toBe("SQL Query Run")
  })

  it("handles empty and edge inputs without leaking separators", () => {
    expect(humanizeKey("")).toBe("")
    expect(humanizeKey("__")).toBe("")
    expect(humanizeKey("data__qa")).toBe("Data QA")
  })
})

describe("dimensionDefinition", () => {
  // Owner-ratified 2026-09-02; the backend source of truth is
  // FLUENCY_DIMENSIONS in apps/api/app/services/fluency_framework.py.
  it("carries the ratified Adaptive Flexibility definition verbatim", () => {
    expect(dimensionDefinition("adaptive_flexibility")).toBe(
      "Taking feedback and adjusting to improve how you work.",
    )
  })
})


it("keeps the Discernment definition without a double-weight claim", () => {
  expect(dimensionDefinition("discernment")).toBe(
    "Critically evaluating AI output against the actual evidence before it ships.",
  )
})
