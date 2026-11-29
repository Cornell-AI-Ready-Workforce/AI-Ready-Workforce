/**
 * candidate-feedback-sanitize — render-time cleanup for model-written candidate
 * feedback text: trim, remove bidi controls and workspace folder prefixes, and
 * return null for empty text. No word list withholds text (L176).
 */

import { describe, expect, it } from "vitest"

import {
  sanitizeCoachingList,
  sanitizeCoachingText,
  sanitizeQuotingText,
} from "@/lib/aiw/candidate-feedback-sanitize"

describe("sanitizeCoachingText", () => {
  it("returns the trimmed text", () => {
    expect(sanitizeCoachingText("  You framed the tradeoff clearly.\n")).toBe("You framed the tradeoff clearly.")
  })

  it("removes bidi controls, so the text shows in its stored order", () => {
    expect(sanitizeCoachingText('The source says "\u2067Book Tuesday."\u2069')).toBe('The source says "Book Tuesday."')
  })

  it.each([null, "   ", "\u2066\u2069"])("returns null for empty input: %s", (text) => {
    expect(sanitizeCoachingText(text)).toBeNull()
  })

  it.each([
    "You were confident in the Tuesday room.",
    'You wrote "Should we reject the Thursday room?" first.',
    "We recommend advancing this candidate.",
  ])("withholds no text for its words (L176): %s", (text) => {
    expect(sanitizeCoachingText(text)).toBe(text)
  })
})

it("sanitizeQuotingText is the same function as sanitizeCoachingText", () => {
  expect(sanitizeQuotingText).toBe(sanitizeCoachingText)
})

describe("sanitizeCoachingList", () => {
  it("drops empty entries and keeps the rest", () => {
    expect(sanitizeCoachingList(["You framed the tradeoff clearly.", "  ", "", " Add a one-line risk note. "])).toEqual([
      "You framed the tradeoff clearly.",
      "Add a one-line risk note.",
    ])
  })
})

it("removes workspace folder prefixes from coaching text and lists", () => {
  const text = "Open sources/space_availability.xlsx and reconcile room capacity against outputs/Follow-up email to Dana"
  const expected = "Open space_availability.xlsx and reconcile room capacity against Follow-up email to Dana"
  expect(sanitizeCoachingText(text)).toBe(expected)
  expect(sanitizeCoachingList([text])).toEqual([expected])
})
