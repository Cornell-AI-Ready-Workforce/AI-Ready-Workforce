import { readFileSync } from "node:fs"
import path from "node:path"
import { describe, expect, it } from "vitest"

import {
  DECK_REFUSAL_FALLBACK,
  DECK_REFUSAL_MESSAGES,
  deckRefusalMessage,
} from "@/components/candidate/cowork/deck-editor"
import {
  OUTPUT_REFUSAL_FALLBACK,
  OUTPUT_REFUSAL_MESSAGES,
  outputRefusalMessage,
} from "@/components/candidate/cowork/formats/output/output-refusals"

const repoRoot = path.resolve(__dirname, "../../../../..")

function rules(file: string, pattern: RegExp, group: number): string[] {
  const source = readFileSync(path.join(repoRoot, file), "utf8")
  return [...source.matchAll(pattern)].map((match) => match[group])
}

// The server validator, the client sanitizer, the draft check, and the host's op limit name every refusal rule.
// The server raises a rule by name, or through a `rule` or `text_rule` variable
// that a branch sets, sometimes as `rule = 'a' if … else 'b'`.
const RAISED_RULES = new Set([
  ...[
    "apps/api/app/core/deck_html.py",
    "apps/api/app/content/deck_html_rules.py",
    "apps/api/app/core/deck_html_styles.py",
    "apps/api/app/core/deck_html_operations.py",
  ].flatMap((file) => [
    ...rules(file, /_fail\((['"])([a-z0-9_]+)\1/g, 2),
    ...rules(file, /\b(?:text_)?rule = (['"])([a-z0-9_]+)\1/g, 2),
    ...rules(file, /\b(?:text_)?rule = [^\n]* else (['"])([a-z0-9_]+)\1/g, 2),
  ]),
  ...rules("apps/app/components/candidate/cowork/deck-sanitize.ts", /refuse\("([a-z0-9_]+)"\)/g, 1),
  ...rules("apps/app/components/candidate/cowork/deck-editor.ts", /"(insert_anchor)"/g, 1),
  "op_count",
])

// The rows of the first rule table after a marker sentence in DESIGN.md.
function refusalTable(design: string, marker: string): Record<string, string> {
  const start = design.indexOf("| Rule | Message |", design.indexOf(marker))
  const end = design.indexOf("\n\n", start)
  return Object.fromEntries([...design.slice(start, end).matchAll(/^\| `([a-z0-9_]+)` \| (.*) \|$/gm)].map((row) => [row[1], row[2]]))
}

describe("deck refusal copy", () => {
  it("has one sentence for every rule the validators raise", () => {
    expect(RAISED_RULES.size).toBeGreaterThan(40)
    expect(Object.keys(DECK_REFUSAL_MESSAGES).sort()).toEqual([...RAISED_RULES].sort())
  })

  it("matches the DESIGN.md refusal table word for word", () => {
    const design = readFileSync(path.join(repoRoot, "DESIGN.md"), "utf8")
    const table = refusalTable(design, "never the rule code (L198):")
    expect(table).toEqual(DECK_REFUSAL_MESSAGES)
    expect(design).toContain(`| Any other rule | ${DECK_REFUSAL_FALLBACK} |`)
  })

  it("never shows the candidate a code", () => {
    for (const [rule, sentence] of Object.entries(DECK_REFUSAL_MESSAGES)) {
      expect(sentence, rule).not.toContain("deck_html_invalid")
      expect(sentence, rule).not.toMatch(/[a-z0-9]+_[a-z0-9_]+/)
      expect(RAISED_RULES.has(sentence), rule).toBe(false)
      expect(deckRefusalMessage(rule)).toBe(sentence)
    }
  })

  it("returns the fallback for an unknown rule", () => {
    expect(deckRefusalMessage("not_a_rule")).toBe(DECK_REFUSAL_FALLBACK)
    expect(DECK_REFUSAL_FALLBACK).not.toMatch(/[a-z0-9]+_[a-z0-9_]+/)
  })
})

// Every rule the output validator raises by name; it shares the deck's character rules.
const OUTPUT_RAISED_RULES = new Set(
  [
    "apps/api/app/core/output_html.py",
    "apps/api/app/core/output_html_allowlist.py",
    "apps/api/app/core/output_html_declarations.py",
    "apps/api/app/core/output_html_elements.py",
    "apps/api/app/core/output_html_operations.py",
    "apps/api/app/core/output_html_scope.py",
    "apps/api/app/core/output_html_styles.py",
    "apps/api/app/core/output_html_text.py",
    "apps/api/app/content/output_html_rules.py",
    "apps/api/app/core/deck_html.py",
  ].flatMap((file) => rules(file, /\b_?fail\((['"])([a-z0-9_]+)\1/g, 2)),
)

describe("output refusal copy", () => {
  it("matches the DESIGN.md output table word for word", () => {
    const design = readFileSync(path.join(repoRoot, "DESIGN.md"), "utf8")
    expect(refusalTable(design, "A refused output save")).toEqual(OUTPUT_REFUSAL_MESSAGES)
    expect(design).toContain(`| Any other rule | ${OUTPUT_REFUSAL_FALLBACK} |`)
  })

  it("has its own sentence only for rules the output validator raises", () => {
    expect(OUTPUT_RAISED_RULES.size).toBeGreaterThan(40)
    for (const rule of Object.keys(OUTPUT_REFUSAL_MESSAGES)) expect(OUTPUT_RAISED_RULES.has(rule), rule).toBe(true)
  })

  it("reads the server's sentences from the shared rule table and keeps the deck fallback", () => {
    // refusals.py reads the same table (RULES["refusals"]).
    const rulesJson = JSON.parse(readFileSync(path.join(repoRoot, "apps/api/app/resources/output_html_rules.json"), "utf8"))
    const serverOwn: Record<string, string> = rulesJson.refusals.messages
    const generic: string = rulesJson.refusals.generic
    expect(Object.keys(serverOwn).length).toBeGreaterThan(5)
    expect(serverOwn).toEqual(OUTPUT_REFUSAL_MESSAGES)
    expect(generic).toBe(OUTPUT_REFUSAL_FALLBACK)
    expect(OUTPUT_REFUSAL_FALLBACK).toBe(DECK_REFUSAL_FALLBACK)
    // refusals.py output_refusal_message: the rule's own sentence, else the generic one.
    const rules = new Set([...OUTPUT_RAISED_RULES, ...Object.keys(DECK_REFUSAL_MESSAGES), "not_a_rule"])
    for (const rule of rules) expect(outputRefusalMessage(rule), rule).toBe(serverOwn[rule] ?? generic)
    // Rules typing cannot trigger show the fallback, even where the deck has a sentence (owner decision).
    for (const rule of ["attribute_size", "css_same_color", "duplicate_attribute", "missing_id", "notes_count", "slide_layout", "svg_element"]) {
      expect(outputRefusalMessage(rule), rule).toBe(OUTPUT_REFUSAL_FALLBACK)
    }
  })
})
