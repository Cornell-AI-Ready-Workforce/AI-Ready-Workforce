// @vitest-environment jsdom
// Selector subject kinds: only a positive :is()/:where() group on the subject
// proves a kind. apps/api/tests/test_output_html_selector_kind.py holds the
// same cases, the same grammar and the same seeds for the server.
import { describe, expect, it } from "vitest"

import { readOutput } from "@/lib/aiw/output-html/sanitize"

// The server test's doc() helper (apps/api/tests/output_html_helpers.py).
const doc = (style: string) =>
  '<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document"><head>' +
  `<meta charset="utf-8"><title>T</title><style>${style}</style></head><body><main data-doc>` +
  '<p data-id="p1">x</p></main></body></html>'
const rule = (style: string) => readOutput(doc(style)).rule

const TRANSFORM = "transform:rotate(1deg)"

// mulberry32, as in the server test, so both languages build the same selectors.
function random(seed: number): () => number {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state)
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296
  }
}

const TYPES = ["", "", "p", "div", "rect", "circle"]
const GROUPS = ["is", "where", "not"]
const SEEDS = [1, 2, 3, 5, 8]
const PER_SEED = 60

// One or two compound selectors: a type, then up to two of a class, an
// attribute or (to depth 3) a nested :is()/:where()/:not() group.
function selectorList(next: () => number, depth: number): string {
  const selectors: string[] = []
  for (let count = 1 + Math.floor(next() * 2); count > 0; count -= 1) {
    const parts = [TYPES[Math.floor(next() * TYPES.length)]]
    for (let extra = Math.floor(next() * 3); extra > 0; extra -= 1) {
      const choice = Math.floor(next() * (depth < 3 ? 5 : 2))
      if (choice === 0) parts.push(".a")
      else if (choice === 1) parts.push("[data-id]")
      else parts.push(`:${GROUPS[choice - 2]}(${selectorList(next, depth + 1)})`)
    }
    selectors.push(parts.join("") || ".a")
  }
  return selectors.join(", ")
}

const FIRST_SELECTORS = [":not(:where(circle.a), [data-id]), .a", "rect", ":is(.a, div:where(rect[data-id]))"]

describe("output selector subject kinds", () => {
  it.each([
    ["[data-id]", ":not(:is(rect))", TRANSFORM],
    ["p", ":not(:is(rect))", "opacity:.5"],
    ["p", ":not(:is(div))", "display:flex"],
  ])("refuses %s's code for %s{%s}", (control, selector, declaration) => {
    const expected = rule(`${control}{${declaration}}`)
    expect(expected).not.toBeNull()
    expect(rule(`${selector}{${declaration}}`)).toBe(expected)
  })

  it.each([
    ":not(:where(rect))",
    "[data-id]:not(:is(rect))",
    "p:not(:is(rect))",
    ":not(:is(rect), .x)",
    ":not(:not(:is(rect)))",
    ":is(:not(:is(rect)))",
    ":has(:is(rect))",
    ":nth-child(1 of :is(rect))",
    "[data-x=:is(rect)]",
  ])("takes no kind from a group off the subject in %s", (selector) => {
    expect(rule(`${selector}{${TRANSFORM}}`)).toBe("css_overlay")
  })

  it.each([
    ":is(rect)",
    "rect:is(.a, .b)",
    ":is(rect):not(.x)",
    ":is(rect):not(:is(p))",
    ":not(:is(p)):is(rect)",
    ":where(rect, rect.a)",
    ":is(rect):has(.a)",
  ])(
    "keeps the kind a group on the subject proves in %s",
    (selector) => {
      expect(rule(`${selector}{${TRANSFORM}}`)).toBeNull()
    },
  )

  it("builds the server test's selectors", () => {
    const next = random(SEEDS[0])
    expect([0, 1, 2].map(() => selectorList(next, 1))).toEqual(FIRST_SELECTORS)
  })

  it("never proves a shape for :not(:is(S))", () => {
    let shapes = 0
    for (const seed of SEEDS) {
      const next = random(seed)
      for (let index = 0; index < PER_SEED; index += 1) {
        const selectors = selectorList(next, 1)
        if (rule(`:is(${selectors}){${TRANSFORM}}`) === null) shapes += 1
        expect(rule(`:not(:is(${selectors})){${TRANSFORM}}`), `${seed} ${selectors}`).toBe("css_overlay")
      }
    }
    // The grammar reaches shape kinds, so the wrapped check is not vacuous.
    expect(shapes).toBeGreaterThan(0)
  })
})
