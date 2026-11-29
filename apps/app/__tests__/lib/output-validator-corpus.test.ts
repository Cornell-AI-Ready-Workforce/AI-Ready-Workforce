// @vitest-environment jsdom
// The mirror parses with DOMParser, so this lib test runs in jsdom.
import { readFileSync } from "node:fs"

import { afterAll, describe, expect, it } from "vitest"

import { applyOutputOps } from "@/lib/aiw/output-html/operations"
import { readOutput } from "@/lib/aiw/output-html/sanitize"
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

// The API's parity corpus; apps/api/tests/test_output_validator_corpus.py runs every case.
const CORPUS: Array<InputCase | OpCase> = JSON.parse(readFileSync(appPath("../api/tests/fixtures/output_validator_corpus.json"), "utf8"))

// As the server test does: parse input_html, or apply ops to base_html and parse the result.
function read(entry: InputCase | OpCase) {
  if ("input_html" in entry) return readOutput(entry.input_html)
  const applied = applyOutputOps(entry.base_html, entry.ops)
  return applied.rule === null ? readOutput(applied.canonical) : { output: null, rule: applied.rule }
}

let ran = 0

describe("output validator corpus", () => {
  it("holds whole-document and op-path cases", () => {
    expect(CORPUS.filter((entry) => "input_html" in entry).length).toBeGreaterThan(0)
    expect(CORPUS.filter((entry) => "ops" in entry).length).toBeGreaterThan(0)
  })

  it.each(CORPUS.map((entry) => [entry.name, entry] as const))("gives the server's answer for %s", (_name, entry) => {
    ran += 1
    const { output, rule } = read(entry)

    if (entry.verdict === "refused") {
      expect(rule).toBe(entry.refusal_code)
      return
    }
    expect(rule).toBeNull()
    expect(output!.canonical).toBe(entry.canonical_html)
    expect(output!.markdown).toBe(entry.extracted_text)
    // Canonical HTML reads back to itself, as the server test checks.
    expect(readOutput(entry.canonical_html!).output?.canonical).toBe(entry.canonical_html)
  })

  // afterAll runs after every case in any test order; a failure here fails the file.
  afterAll(() => {
    expect(ran).toBe(CORPUS.length)
  })
})
