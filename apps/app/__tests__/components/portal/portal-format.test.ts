import { describe, expect, it } from "vitest"

import { formatPercent } from "@/components/portal/portal-format"

describe("formatPercent", () => {
  it("prints less than one percent only below one percent, also when the division rounds down", () => {
    expect(formatPercent(0.0006999999, 0.07)).toBe("<1%")
    // 0.0007 / 0.07 is 0.009999999999999998.
    expect(formatPercent(0.0007, 0.07)).toBe("1%")
    expect(formatPercent(0.0011, 0.07)).toBe("2%")
    expect(formatPercent(0, 0.07)).toBe("0%")
    expect(formatPercent(0, 0)).toBe("—")
  })
})
