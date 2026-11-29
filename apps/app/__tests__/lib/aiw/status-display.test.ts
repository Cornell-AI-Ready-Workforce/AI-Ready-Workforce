/**
 * status-display — the shared entity-status → tone + label mapper (WS17 R2).
 *
 * Checks: representative values of every enum resolve to a fixed semantic tone
 * (neutral/warn/success/error/unavailable/running) with a plain label — never the raw
 * backend string — and every unrecognized value takes the honest unknown
 * fallback (WS17 L2/L3 + AGENTS.md no-silent-default rule).
 */

import { describe, expect, it } from "vitest"

import {
  TONE_TO_BADGE_VARIANT,
  describeAssessmentRunStatus,
  describeSessionStatus,
  describeReviewLifecycle,
  describeScenarioStatus,
  describeStaffAccountStatus,
  unknownStatus,
  type StatusTone,
} from "@/lib/aiw/status-display"

const VALID_TONES: StatusTone[] = ["neutral", "warn", "success", "error", "unavailable", "running"]

// One known value per mapper.
const ENUMS: Array<[string, (raw: string) => ReturnType<typeof describeSessionStatus>, Record<string, StatusTone>]> = [
  [
    "review lifecycle",
    describeReviewLifecycle, { awaiting_review: "neutral" },
  ],
  [
    "assessment run status",
    describeAssessmentRunStatus, { draft: "neutral" },
  ],
  [
    "session status",
    describeSessionStatus, { scoring: "running" },
  ],
  [
    "scenario status",
    describeScenarioStatus, { not_registered: "unavailable" },
  ],
]

describe.each(ENUMS)("%s — known status", (_name, describe_, cases) => {
  it.each(Object.entries(cases))("%s → tone %s, plain non-raw label", (raw, expectedTone) => {
    const result = describe_(raw)
    expect(result.tone).toBe(expectedTone)
    expect(VALID_TONES).toContain(result.tone)
    expect(result.unknown).toBe(false)
    expect(result.running).toBe(expectedTone === "running")
    // Label is a curated plain string, never the raw backend token.
    expect(result.label.length).toBeGreaterThan(0)
    expect(result.label).not.toBe(raw)
    expect(result.label).not.toMatch(/_/)
  })
})

describe("describeStaffAccountStatus", () => {
  // Labels are the WS23 portal copy; an expired setup link is attention-soon
  // (warn), not an error.
  it.each([
    ["active", "success", "Active"],
    ["pending", "neutral", "Setup pending"],
    ["expired", "warn", "Setup link expired"],
    ["disabled", "neutral", "Disabled"],
  ])("%s → %s %s", (raw, tone, label) => {
    expect(describeStaffAccountStatus(raw)).toMatchObject({ tone, label, unknown: false })
  })
})

describe("unknownStatus", () => {
  it("discloses the raw value without rendering it as the label", () => {
    const result = unknownStatus("weird_status")
    expect(result).toEqual({
      tone: "neutral",
      label: "Unknown",
      running: false,
      unknown: true,
      raw: "weird_status",
    })
  })
})

describe("TONE_TO_BADGE_VARIANT", () => {
  it("maps every static tone to a badge variant and omits running", () => {
    expect(TONE_TO_BADGE_VARIANT).toEqual({
      neutral: "neutral",
      warn: "warn",
      success: "success",
      error: "ruby",
      unavailable: "navy",
    })
    expect("running" in TONE_TO_BADGE_VARIANT).toBe(false)
  })
})
