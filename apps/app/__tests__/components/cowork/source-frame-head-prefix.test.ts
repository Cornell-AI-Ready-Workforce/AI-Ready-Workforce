import { readFileSync } from "node:fs"
import { resolve } from "node:path"

import { describe, expect, it } from "vitest"

import { buildSourceSrcdoc, SOURCE_FRAME_CSP } from "@/components/candidate/cowork/source-frame-document"

// The head-prefix corpus that pack validation (apps/api) also runs: both sides
// must give every case the same verdict.
const CORPUS = resolve(import.meta.dirname, "../../../../api/fixtures/source_html_v1/head_prefix_cases.json")
const cases = JSON.parse(readFileSync(CORPUS, "utf8")) as Array<{ name: string; input: string; accepted: boolean }>

describe("source frame head prefix corpus", () => {
  it.each(cases)("$name: accepted is $accepted", ({ input, accepted }) => {
    const srcdoc = buildSourceSrcdoc(input, null, "light")
    expect(srcdoc !== null).toBe(accepted)
    if (srcdoc === null) return
    // The browser's parser agrees: the CSP is head's next element after meta[charset].
    const head = new DOMParser().parseFromString(srcdoc, "text/html").head
    expect(head.firstElementChild?.getAttribute("charset")?.toLowerCase()).toBe("utf-8")
    expect(head.firstElementChild?.nextElementSibling?.getAttribute("content")).toBe(SOURCE_FRAME_CSP)
    expect(Array.from(head.childNodes).indexOf(head.firstElementChild!)).toBeLessThanOrEqual(1)
  })
})
