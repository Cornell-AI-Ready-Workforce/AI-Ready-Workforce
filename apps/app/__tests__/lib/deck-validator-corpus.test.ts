// @vitest-environment jsdom
// The sanitizer parses with DOMParser, so this lib test runs in jsdom.
import { readFileSync } from "node:fs"

import { afterAll, describe, expect, it } from "vitest"

import { DECK_TEMPLATE_CSS, deckMarkdown, readDeck } from "@/components/candidate/cowork/deck-sanitize"
import { appPath } from "@/__tests__/test-paths"

type Verdict = {
  name: string
  verdict: "accepted" | "refused"
  refusal_code: string | null
  canonical_html: string | null
  extracted_text: string | null
}
type InputCase = Verdict & { input_html: string }
type OpCase = Verdict & { base_html: string; ops: unknown[] }

// The API's parity corpus; apps/api/tests/test_deck_validator_corpus.py runs every case.
const CORPUS: Array<InputCase | OpCase> = JSON.parse(readFileSync(appPath("../api/tests/fixtures/deck_validator_corpus.json"), "utf8"))
const INPUT_CASES = CORPUS.filter((entry): entry is InputCase => "input_html" in entry)
// Server only: a base_html + ops case (including the scoped_save form) exercises
// apply_ops and enforce_element_scope. The browser never applies ops; it sends
// them, and the server's answer is the save's answer.
const OP_CASES = CORPUS.filter((entry): entry is OpCase => "base_html" in entry && "ops" in entry)

let ran = 0

describe("deck validator corpus", () => {
  it("holds only whole-document and op-path cases", () => {
    expect(INPUT_CASES.length).toBeGreaterThan(0)
    expect(INPUT_CASES.length + OP_CASES.length).toBe(CORPUS.length)
  })

  it("holds the server's template stylesheet", () => {
    const template = readFileSync(appPath("../api/app/resources/deck_template.html"), "utf8")
    expect(DECK_TEMPLATE_CSS).toBe(template.split("<style>")[1].split("</style>")[0])
  })

  it.each(INPUT_CASES.map((entry) => [entry.name, entry] as const))("gives the server's answer for %s", (_name, entry) => {
    ran += 1
    const { deck, rule } = readDeck(entry.input_html)

    if (entry.verdict === "refused") {
      expect(rule).toBe(entry.refusal_code)
      return
    }
    expect(rule).toBeNull()
    expect(deck!.canonical).toBe(entry.canonical_html)
    expect(deckMarkdown(deck!)).toBe(entry.extracted_text)
  })

  // afterAll runs after every case in any test order; a failure here fails the file.
  afterAll(() => {
    expect(ran).toBe(INPUT_CASES.length)
  })
})
