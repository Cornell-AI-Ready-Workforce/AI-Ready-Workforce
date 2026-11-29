import { describe, expect, it } from "vitest"

import {
  compareUsageToBaseline,
  countRawStatusRenders,
} from "../../scripts/check-status-through-mapper.mjs"

describe("status mapper guard — raw-render detection", () => {
  it("flags humanizeKey on a status field", () => {
    expect(countRawStatusRenders(`<Badge>{humanizeKey(run.status)}</Badge>`)).toBe(1)
    expect(countRawStatusRenders(`{humanizeKey(snapshot.summary.session_status)}`)).toBe(1)
  })

  it("flags underscore-humanizing a status field", () => {
    expect(countRawStatusRenders(`<p>{participant.launch_status.replace(/_/g, " ")}</p>`)).toBe(1)
  })

  it("flags a status property rendered as a JSX child", () => {
    expect(countRawStatusRenders(`<Badge variant="navy">{run.status}</Badge>`)).toBe(1)
    expect(countRawStatusRenders(`<td>{job.status}</td>`)).toBe(1)
  })

  it("does not flag status routed through the mapper", () => {
    expect(
      countRawStatusRenders(`<StatusBadge display={describeAssessmentRunStatus(run.status)} />`),
    ).toBe(0)
    expect(countRawStatusRenders(`const tone = describeCaseStatus(c.status).tone`)).toBe(0)
  })

  it("does not flag status used only as a comparison or attribute", () => {
    expect(countRawStatusRenders(`const scored = participant.status === "scored"`)).toBe(0)
    expect(countRawStatusRenders(`<tr data-status={c.status}>`)).toBe(0)
  })
})

describe("status mapper guard — baseline comparison", () => {
  it("reports a new bypassing file", () => {
    expect(compareUsageToBaseline({ "components/employer/new.tsx": 1 }, {})).toEqual([
      expect.stringContaining("new.tsx"),
    ])
  })

  it("reports an increase over the allowance", () => {
    const violations = compareUsageToBaseline({ "a.tsx": 3 }, { "a.tsx": 2 })
    expect(violations).toHaveLength(1)
    expect(violations[0]).toContain("ceiling is 2")
  })

  it("reports a stale allowlist entry so it can only shrink", () => {
    const violations = compareUsageToBaseline({}, { "a.tsx": 1 })
    expect(violations[0]).toContain("stale allowlist entry")
  })

  it("passes when usage matches the allowance", () => {
    expect(compareUsageToBaseline({ "a.tsx": 2 }, { "a.tsx": 2 })).toEqual([])
  })
})
