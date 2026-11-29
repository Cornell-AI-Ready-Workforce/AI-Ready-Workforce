/**
 * The document profile as an output's base layer (L601, L605): the profile's
 * rules sit in a cascade layer before the output's own stylesheet, so a rule
 * the output's stylesheet sets on the same element wins. set_font writes an
 * inline style, which wins over both. Split from document-profile.test.tsx at
 * its size limit.
 */

import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"

afterEach(cleanup)

const style = (element: Element) => getComputedStyle(element)

describe("the document profile as an output's base layer", () => {
  // The Acme v4 bundle's output 01_onboarding_plan_draft: its drawn table is a
  // bold header bar (p.cols) over rows (h3.sub, ul.rows). Rules copied as stored.
  const ACME_CSS = [
    "*{box-sizing:border-box;margin:0;padding:0}",
    "body{background:var(--doc-bg);color:var(--doc-fg);font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.15}",
    "h2{margin:16px 0 7px;padding-bottom:3px;border-bottom:1px solid var(--doc-accent);font-size:16.67px;font-weight:700;color:var(--doc-accent)}",
    "p.cols{margin:0;padding:4px 6px;border:0.67px solid var(--doc-fg);background:var(--doc-accent-fill);color:var(--doc-on-accent);font-size:12px;font-weight:700}",
    "h3.sub{margin:0;padding:4px 6px;border:0.67px solid var(--doc-fg);border-top:0;background:var(--doc-surface);font-size:12px}",
    "ul.rows{margin:0 0 8px;padding:0;list-style-type:none;font-size:12px}",
    "ul.rows > li{margin:0;padding:4px 6px;border:0.67px solid var(--doc-fg);border-top:0}",
  ].join("")
  const ACME_OUTPUT = `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="document"><head><meta charset="utf-8"><title>Onboarding plan</title><style>${ACME_CSS}</style></head><body><main data-doc><h1 data-id="b-1">Onboarding plan</h1><p data-id="b-2">Role:</p><p data-id="b-3">Reports to:</p><h2 data-id="b-4">Week-one schedule</h2><p data-id="b-5" class="cols">Time | Activity | With whom</p><h3 data-id="b-6" class="sub">Monday, November 16</h3><ul class="rows"><li data-id="b-7">9:00 | Welcome | Dana</li></ul></main></body></html>`
  const mountOutput = (content: string) => {
    const template = outputTemplateArtifact("document.html")
    const output = { ...template, latest_revision: { ...template.latest_revision!, content } }
    render(<FileViewerPane artifact={output} requestedTitle="document.html" loading={false} error={null} onClose={vi.fn()} />)
    return screen.getByTestId("output-page").shadowRoot!
  }

  it("gives a stored output's title, header bar and rows one width", () => {
    const shadow = mountOutput(ACME_OUTPUT)
    const blocks = ["h1", '[data-id="b-2"]', "p.cols", "h3.sub", "ul.rows", "h2"].map((selector) => style(shadow.querySelector(selector)!))
    expect(new Set(blocks.map((block) => `${block.boxSizing} ${block.maxWidth}`))).toEqual(new Set([`border-box ${blocks[0].maxWidth}`]))
    expect(blocks[0].maxWidth).not.toBe("none")
  })

  it("keeps each word in a table cell whole", () => {
    // L626: the profile's cells use overflow-wrap:break-word, so a table wider
    // than the pane scrolls the page sideways. jsdom has no layout; the browser look checks it.
    const table = '<table><thead><tr data-id="b-8"><th data-id="b-8h1">Name</th><th data-id="b-8h2">Role</th></tr></thead><tbody><tr data-id="b-9"><td data-id="b-9c1">Renee Calloway</td><td data-id="b-9c2"></td></tr></tbody></table>'
    const shadow = mountOutput(ACME_OUTPUT.replace("</main>", `${table}</main>`))
    expect(Array.from(shadow.querySelectorAll("th,td"), (cell) => style(cell).overflowWrap)).toEqual(["break-word", "break-word", "break-word", "break-word"])
  })

  it("draws a set_font result over the profile", () => {
    const result = applyOutputOps(ACME_OUTPUT, [{ kind: "set_font", id: "b-2", family: "Georgia, serif", size: 18, weight: 600 }])
    const shadow = mountOutput(result.canonical!)
    const [changed, other] = ['[data-id="b-2"]', '[data-id="b-3"]'].map((selector) => style(shadow.querySelector(selector)!))
    expect([changed.fontFamily, changed.fontSize, changed.fontWeight]).toEqual(["Georgia, serif", "18px", "600"])
    expect([other.fontFamily, other.fontSize]).not.toEqual(["Georgia, serif", "18px"])
  })

  it("comes before the document's own stylesheet, in a cascade layer", () => {
    const shadow = mountOutput(ACME_OUTPUT)
    const styles = Array.from(shadow.querySelectorAll("style"), (node) => node.textContent)
    expect(styles[1]).toBe(`@layer profile{\n${profileStylesheet("document")}\n}`)
    expect(styles.slice(2).some((css) => css.includes(profileStylesheet("document")))).toBe(false)
    // The stored h2 rule (weight 700, accent colour) wins over the profile's 450.
    expect(style(shadow.querySelector("h2")!).fontWeight).toBe("700")
  })

  it("draws an Assistant's type rule on main over the profile; a body rule gives way", () => {
    const withMain = ACME_OUTPUT.replace("</style>", "main[data-doc]{font-family:Georgia, serif;font-size:16px;line-height:1.4}</style>")
    const paragraph = style(mountOutput(withMain).querySelector('[data-id="b-2"]')!)
    expect([paragraph.fontFamily, paragraph.fontSize]).toEqual(["Georgia, serif", "16px"])
    cleanup()
    // The stored body rule (Arial 14px) gives way to the profile (owner pick B, L605).
    const stored = style(mountOutput(ACME_OUTPUT).querySelector('[data-id="b-2"]')!)
    expect([stored.fontFamily, stored.fontSize]).toEqual(["system-ui, sans-serif", "15px"])
  })
})
