import fs from "node:fs"
import path from "node:path"
import { describe, expect, it } from "vitest"

const appRoot = path.resolve(__dirname, "../../..")

const REPORT_SURFACE_FILES = [
  "components/candidate/attempt-comparison-chart.tsx",
  "components/candidate/session-feedback-view.tsx",
]

const FORBIDDEN_WEIGHT_BADGE_PATTERNS: Array<{ label: string; pattern: RegExp }> = [
  {
    // Leading (?<![\p{L}\p{N}]) keeps the "2x" inside identifiers like `a2x`
    // from false-positiving as a rendered weight badge.
    label: "numeric multiplier badge",
    pattern: /(?:[·•]\s*)?(?<![\p{L}\p{N}])2\s*(?:×|x)(?![\p{L}\p{N}])/giu,
  },
  {
    label: "numeric weight badge",
    pattern: /\bweight(?:ed)?\s*(?::|=|is)?\s*2(?:\.0)?(?!\d)/giu,
  },
]

const FORBIDDEN_PATTERNS: Array<{ label: string; pattern: RegExp }> = [
  {
    label: "legacy Button variants",
    pattern: /<Button(?=[^>]*variant="(?:default|outline|secondary)")/g,
  },
  {
    label: "legacy Badge variants",
    pattern: /<Badge(?=[^>]*variant="(?:default|outline|secondary)")/g,
  },
  {
    label: "large rounded dense UI",
    pattern: /rounded-(?:xl|2xl|3xl|4xl)|rounded-\[(?:16px|20px|22px|24px|32px)\]/g,
  },
  {
    label: "untokenized white surface or foreground",
    pattern: /(?:bg|text)-white/g,
  },
  {
    label: "inline typography or color style bypassing design tokens",
    pattern: /style=\{\{[^}]*?(?:backgroundColor|boxShadow|fontSize|fontWeight|letterSpacing|lineHeight)/g,
  },
  {
    label: "gradient-heavy visual treatment",
    pattern: /bg-gradient|linear-gradient|radial-gradient/g,
  },
  {
    label: "tenant-specific product framing",
    pattern: /\b\w*Cornell\b/g,
  },
  {
    // No identity verification is performed; a hardcoded "Identity match:
    // Verified" trust signal fabricates a security guarantee on a hiring
    // decision surface (rule 6 + no-confidence-UI).
    label: "fabricated identity-verification trust signal",
    pattern: /Identity match/g,
  },
]

describe("report surface design contract guard", () => {
  it("keeps report, debrief, and replay surfaces tenant-agnostic and on contract primitives", () => {
    const violations: string[] = []

    for (const relativeFile of REPORT_SURFACE_FILES) {
      const source = fs.readFileSync(path.join(appRoot, relativeFile), "utf8")
      for (const { label, pattern } of FORBIDDEN_PATTERNS) {
        for (const match of source.matchAll(pattern)) {
          const line = source.slice(0, match.index).split("\n").length
          violations.push(`${relativeFile}:${line} ${label}: ${match[0]}`)
        }
      }
    }

    expect(violations).toEqual([])
  })

  it("keeps the canonical deliver label and numeric weight badges off report surfaces", () => {
    const labelSource = fs.readFileSync(path.join(appRoot, "lib/dimension-labels.ts"), "utf8")
    const violations: string[] = []

    expect(labelSource).toContain('deliver: "Deliverable Quality"')

    for (const relativeFile of REPORT_SURFACE_FILES) {
      const source = fs.readFileSync(path.join(appRoot, relativeFile), "utf8")
      for (const { label, pattern } of FORBIDDEN_WEIGHT_BADGE_PATTERNS) {
        for (const match of source.matchAll(pattern)) {
          const line = source.slice(0, match.index).split("\n").length
          violations.push(`${relativeFile}:${line} ${label}: ${match[0]}`)
        }
      }
    }

    expect(violations).toEqual([])
  })
})
