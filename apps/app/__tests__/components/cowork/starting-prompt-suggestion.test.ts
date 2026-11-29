import { expect, it } from "vitest"

import { STARTING_PROMPT_SUGGESTION } from "@/components/candidate/cowork/cowork-workspace"

it("pins the platform starter text to the backend contract", () => {
  expect(STARTING_PROMPT_SUGGESTION).toBe(
    "Briefly describe each attached source in 1-2 sentences",
  )
})
