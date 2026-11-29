import { describe, expect, it } from "vitest"

import {
  compareUsageToBaseline,
  countDirectUseEffectCalls,
} from "../../scripts/check-no-direct-use-effect.mjs"

describe("direct useEffect migration guard", () => {
  it("counts direct and aliased React useEffect calls", () => {
    expect(
      countDirectUseEffectCalls(`
        import React, { useEffect as useLifecycle } from "react"
        useLifecycle(() => {}, [])
        React.useEffect(() => {}, [])
      `),
    ).toBe(2)
  })

  it("ignores unrelated local functions named useEffect", () => {
    expect(
      countDirectUseEffectCalls(`
        function useEffect() {}
        useEffect()
      `),
    ).toBe(0)
  })

  it("rejects direct Effects in a new file", () => {
    expect(compareUsageToBaseline({ "components/new-panel.tsx": 1 }, {})).toEqual([
      "components/new-panel.tsx: 1 direct useEffect call(s); file is not in the migration baseline",
    ])
  })

  it("rejects an increase above a file's migration ceiling", () => {
    expect(
      compareUsageToBaseline(
        { "components/existing-panel.tsx": 2 },
        { "components/existing-panel.tsx": 1 },
      ),
    ).toEqual([
      "components/existing-panel.tsx: 2 direct useEffect call(s); migration ceiling is 1",
    ])
  })

  it("requires the reviewed allowance to shrink with a refactor", () => {
    expect(
      compareUsageToBaseline(
        { "components/existing-panel.tsx": 1 },
        { "components/existing-panel.tsx": 2 },
      ),
    ).toEqual([
      "components/existing-panel.tsx: 1 direct useEffect call(s); reviewed allowance is 2 (update it with the refactor)",
    ])
  })

  it("rejects a stale allowance after the last Effect is removed", () => {
    expect(
      compareUsageToBaseline({}, { "components/existing-panel.tsx": 1 }),
    ).toEqual([
      "components/existing-panel.tsx: 0 direct useEffect call(s); reviewed allowance is 1 (update it with the refactor)",
    ])
  })
})
