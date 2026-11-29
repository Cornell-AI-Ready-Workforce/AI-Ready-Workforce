import { describe, expect, it } from "vitest"

import { writeErrorMessage } from "@/components/operator/ops-write-errors"
import { OperatorApiError } from "@/lib/aiw/operator-client"

describe("writeErrorMessage", () => {
  it("names a scenario on a retired scorer (L541)", () => {
    const error = new OperatorApiError("scoring_protocol_retired:moves_v1", 409, "scoring_protocol_retired")

    expect(writeErrorMessage(error)).toBe("This scenario uses a retired scorer.")
  })

  it("has its own text for a scenario without a scoring unit", () => {
    const error = new OperatorApiError("scoring_unit_required", 409, "scoring_unit_required")

    expect(writeErrorMessage(error)).toBe("This scenario has no scoring unit. Push its bundle with a scoring/ folder.")
  })
})
