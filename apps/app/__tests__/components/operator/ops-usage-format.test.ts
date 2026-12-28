import { describe, expect, it } from "vitest"

import { axisTicks, formatAxisUsd, formatCompact, formatSpendPerCall, formatUsd } from "@/components/operator/ops-usage-format"

describe("axisTicks", () => {
  it("uses quarters when the axis can print each one exactly", () => {
    expect(axisTicks(20_000_000, "tokens")).toEqual([0, 5_000_000, 10_000_000, 15_000_000, 20_000_000])
    expect(axisTicks(1, "spend")).toEqual([0, 0.25, 0.5, 0.75, 1])
  })

  it("uses halves when a quarter would print rounded", () => {
    expect(axisTicks(0.25, "spend")).toEqual([0, 0.125, 0.25])
    expect(axisTicks(10, "calls")).toEqual([0, 5, 10])
  })

  it("draws only zero and the maximum when a half would print rounded too", () => {
    // $0.0125 and 1,250 tokens would print as $0.013 and 1.3K.
    expect(axisTicks(0.025, "spend")).toEqual([0, 0.025])
    expect(axisTicks(2_500, "tokens")).toEqual([0, 2_500])
    expect(axisTicks(1, "calls")).toEqual([0, 1])
  })

  it("keeps a half that prints exactly", () => {
    expect(axisTicks(250, "tokens")).toEqual([0, 125, 250])
    expect(axisTicks(25_000, "tokens")).toEqual([0, 12_500, 25_000])
    // The calls axis prints whole numbers below 10,000.
    expect(axisTicks(2_500, "calls")).toEqual([0, 1_250, 2_500])
  })

  it("draws only zero and the maximum when the spend maximum is below one cent", () => {
    expect(axisTicks(0.008, "spend")).toEqual([0, 0.008])
    // The smallest spend the API returns has ten decimals.
    expect(axisTicks(0.0000000001, "spend")).toEqual([0, 0.0000000001])
  })
})

describe("ops usage formatting", () => {
  it("rounds money half-up to cents from the exact decimal string", () => {
    expect(formatUsd("0")).toBe("$0.00")
    expect(formatUsd("0.0034")).toBe("<$0.01")
    expect(formatUsd("0.005")).toBe("$0.01")
    // A float would drop 9540.315 to .31.
    expect(formatUsd("9540.3150000000")).toBe("$9,540.32")
  })

  it("never prints an axis value above or below what it is", () => {
    expect(formatAxisUsd(0)).toBe("$0.00")
    expect(formatAxisUsd(0.004)).toBe("<$0.01")
    expect(formatAxisUsd(0.008)).toBe("<$0.01")
    expect(formatAxisUsd(0.01)).toBe("$0.01")
    expect(formatAxisUsd(0.025)).toBe("$0.025")
    expect(formatAxisUsd(20)).toBe("$20.00")
  })

  it("compacts token counts", () => {
    expect(formatCompact(999)).toBe("999")
    expect(formatCompact(340_000)).toBe("340K")
    expect(formatCompact(1_234_567)).toBe("1.2M")
  })

  it("spreads spend over priced calls only, half-up to 3 decimals", () => {
    const metric = { spend_usd: "1.0000000000", input_tokens: 0, output_tokens: 0, calls: 150, unpriced_calls: 50 }
    expect(formatSpendPerCall(metric)).toBe("$0.010")
    expect(formatSpendPerCall({ ...metric, calls: 50 })).toBe("$0.000")
    const one = { ...metric, calls: 1, unpriced_calls: 0 }
    expect(formatSpendPerCall({ ...one, spend_usd: "0.0045000000" })).toBe("$0.005")
    expect(formatSpendPerCall({ ...one, spend_usd: "0.0004000000" })).toBe("<$0.001")
    expect(formatSpendPerCall({ ...one, spend_usd: "1.2345000000" })).toBe("$1.235")
  })
})
