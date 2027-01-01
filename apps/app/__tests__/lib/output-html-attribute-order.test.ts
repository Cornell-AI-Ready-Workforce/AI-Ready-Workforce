// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest"

import { readOutput } from "@/lib/aiw/output-html/sanitize"

afterEach(() => vi.restoreAllMocks())

const FILE = `<!DOCTYPE html>
<html lang="en" data-doc-version="1" data-profile="document">
<head><meta charset="utf-8"><title></title></head>
<body><main data-doc><h1 data-id="plan-01">Plan</h1><p data-id="plan-02"></p></main></body></html>`

it("reads a file the same when the browser moves lang after the other attributes, as Firefox 115 does", () => {
  const expected = readOutput(FILE).output!
  const parse = DOMParser.prototype.parseFromString
  vi.spyOn(DOMParser.prototype, "parseFromString").mockImplementation(function (this: DOMParser, source, type) {
    const parsed = parse.call(this, source, type)
    parsed.documentElement.removeAttribute("lang")
    parsed.documentElement.setAttribute("lang", "en")
    return parsed
  })
  const reading = readOutput(FILE)
  expect(reading.rule).toBeNull()
  expect(reading.output!.canonical).toBe(expected.canonical)
  expect(expected.canonical).toContain('<html lang="en" data-doc-version="1" data-profile="document">')
})
