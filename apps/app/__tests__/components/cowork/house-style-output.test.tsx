/**
 * The house style on document Outputs (L624, owner pick A: "same as source
 * files"): a document Output in a session whose look has a house style takes
 * HOUSE_STYLE_DOCUMENT_CSS in the profile cascade layer, after the document
 * profile, so the Output's own rules and set_font still win (L605). Email and
 * deck Outputs, and a session without a house style, mount as before.
 */

import { act, cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { outputTemplateArtifact } from "@/__tests__/factories/server-format"
import { DocLookContext, docTokenDeclarations } from "@/components/candidate/cowork/doc-theme-tokens"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { mountOutput, readOutputDocument } from "@/components/candidate/cowork/formats/output/output-document"
import { beginEdit, createOutputDraft, insertRowAfter } from "@/components/candidate/cowork/formats/output/output-editor"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { HOUSE_STYLE_DOCUMENT_CSS } from "@/components/candidate/cowork/profiles/house-style"
import type { DocLook } from "@/lib/aiw/cowork-session"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

afterEach(cleanup)

const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
  font_family: "Arial, Helvetica, sans-serif",
}
const HOUSE_LOOK: DocLook = { ...ACME_LOOK, house_style: { cell_highlights: [{ match: "equals", text: "PTO", fill: { light: "#f8cbad", dark: "#5e3a22" } }] } }

const style = (element: Element) => getComputedStyle(element)
const rgb = (hex: string) => `rgb(${[1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16)).join(", ")})`
const LIGHT_TOKENS = Object.fromEntries(docTokenDeclarations("light", ACME_LOOK).split(";").slice(1).map((item) => item.split(":")))
const token = (name: string) => rgb(LIGHT_TOKENS[name])

const PLAN = (css = "", cell = "") => `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="document"><head><meta charset="utf-8"><title>Onboarding plan</title>${css ? `<style>${css}</style>` : ""}</head><body><main data-doc>`
  + '<h1 data-id="t">Onboarding plan</h1><p data-id="f1">Role: Coordinator</p><h2 data-id="s1">Week one</h2><h3 data-id="d1">Monday, November 16</h3>'
  + '<table><thead><tr data-id="h"><th data-id="c0">Time</th><th data-id="c1">With whom</th></tr></thead><tbody>'
  + `<tr data-id="r1"><td data-id="c2">9:00</td><td data-id="c3"${cell}>Dana</td></tr><tr data-id="r2"><td data-id="c4">10:00</td><td data-id="c5">Tom</td></tr><tr data-id="r3"><td data-id="c6">1:00</td><td data-id="c7">PTO</td></tr>`
  + "</tbody></table></main></body></html>"

const revisionOf = (content: string, number = 1): CandidateWorkspaceArtifact => {
  const template = outputTemplateArtifact("document.html")
  const revision_id = `revision-${number}`
  return { ...template, latest_revision_id: revision_id, latest_revision: { ...template.latest_revision!, revision_id, revision_number: number, content } }
}
const pane = (output: CandidateWorkspaceArtifact) => <FileViewerPane artifact={output} requestedTitle="plan.html" loading={false} error={null} editable onSave={vi.fn()} onClose={vi.fn()} />
const viewer = (look: DocLook | undefined, content = PLAN()) => {
  render(<DocLookContext value={look}>{pane(revisionOf(content))}</DocLookContext>)
  return screen.getByTestId("output-page").shadowRoot!
}
const mounted = (content: string, look: DocLook) => {
  const { document, rule } = readOutputDocument(content)
  expect(rule).toBeNull()
  return mountOutput(window.document.createElement("div"), document!, document!.root, "light", "", look)
}
const styles = (shadow: ShadowRoot) => Array.from(shadow.querySelectorAll("style"), (node) => node.textContent)
const cells = (shadow: ShadowRoot, selector: string) => Array.from(shadow.querySelectorAll(selector), (cell) => style(cell).backgroundColor)

describe("a document Output with a house style", () => {
  it("draws the source document rules in the profile layer, after the profile", () => {
    const shadow = viewer(HOUSE_LOOK)
    expect(styles(shadow)[1]).toBe(`@layer profile{\n${profileStylesheet("document")}\n${HOUSE_STYLE_DOCUMENT_CSS}\n}`)
    const h2 = style(shadow.querySelector("h2")!)
    expect([h2.color, h2.borderBottom, h2.paddingBottom, h2.fontSize]).toEqual([token("--doc-accent"), `1px solid ${token("--doc-accent")}`, "4px", "20px"])
    const th = style(shadow.querySelector("th")!)
    expect([th.backgroundColor, th.color, th.boxShadow, th.padding]).toEqual([token("--doc-accent-fill"), token("--doc-on-accent"), "none", "6px 10px"])
    expect(cells(shadow, "tbody td:first-child")).toEqual(["rgba(0, 0, 0, 0)", token("--doc-surface"), "rgba(0, 0, 0, 0)"])
    // Cell highlights are for workbooks: a document cell takes none.
    expect(shadow.querySelector("[data-hl]")).toBeNull()
  })

  it("gives way to set_font, and keeps the house style beside it", () => {
    const result = applyOutputOps(PLAN(), [{ kind: "set_font", id: "s1", family: "Georgia, serif", size: 18, weight: 600 }])
    const shadow = viewer(HOUSE_LOOK, result.canonical!)
    expect(styles(shadow)[1]).toContain(HOUSE_STYLE_DOCUMENT_CSS)
    const h2 = style(shadow.querySelector("h2")!)
    expect([h2.fontFamily, h2.fontSize, h2.color]).toEqual(["Georgia, serif", "18px", token("--doc-accent")])
  })

  it("draws a row added in the editor on its alternate colour; the edit affordances stay", () => {
    const edit = (look: DocLook) => {
      const { document } = readOutputDocument(PLAN())
      const draft = createOutputDraft(document!, PLAN())
      const host = window.document.body.appendChild(window.document.createElement("div"))
      const shadow = mountOutput(host, draft.document, draft.root, "light", "", look)
      insertRowAfter(draft, shadow.querySelector('[data-id="r1"]')!)
      const cell = shadow.querySelector('[data-id="c3"]')!
      beginEdit(draft, cell)
      const drawn = style(cell)
      const result = { rows: cells(shadow, "tbody td:first-child"), cell: [drawn.outline, drawn.outlineOffset, drawn.cursor], app: styles(shadow).at(-1) }
      host.remove()
      return result
    }
    const house = edit(HOUSE_LOOK)
    expect(house.rows).toEqual(["rgba(0, 0, 0, 0)", token("--doc-surface"), "rgba(0, 0, 0, 0)", token("--doc-surface")])
    expect(house.cell).toContain("text")
    const plain = edit(ACME_LOOK)
    expect([house.cell, house.app]).toEqual([plain.cell, plain.app])
  })

  it("leaves the DOM, the text and a selection as they are; only the stylesheet differs", () => {
    const read = (shadow: ShadowRoot) => {
      const range = document.createRange()
      range.selectNodeContents(shadow.querySelector("main")!)
      return { dom: shadow.querySelector("html")!.outerHTML, text: shadow.querySelector("main")!.textContent, quote: range.toString(), styles: styles(shadow) }
    }
    const plain = read(viewer(ACME_LOOK))
    cleanup()
    const house = read(viewer(HOUSE_LOOK))
    expect([house.dom, house.text, house.quote]).toEqual([plain.dom, plain.text, plain.quote])
    expect(house.styles.filter((css, index) => css !== plain.styles[index])).toEqual([`@layer profile{\n${profileStylesheet("document")}\n${HOUSE_STYLE_DOCUMENT_CSS}\n}`])
  })
})

describe("a document Output that declares a colour or background", () => {
  const PLAIN_LAYER = `@layer profile{\n${profileStylesheet("document")}\n}`

  it.each([
    "main[data-doc] th{background:var(--doc-surface)}",
    "main[data-doc] th{color:var(--doc-accent)}",
    "main[data-doc] th{color:var(--doc-fg)}",
    "main[data-doc] tbody{background:var(--doc-accent-fill)}main[data-doc] td{color:var(--doc-on-accent)}",
    "td{background-color:var(--doc-surface)}",
    "tr{background:var(--doc-surface)}",
    "h2{color:var(--doc-fg)}",
    "@media print{th{color:var(--doc-fg)}}",
    "TH{COLOR:var(--doc-fg)}",
  ])("draws %s without the house style, as without one", (css) => {
    const house = mounted(PLAN(css), HOUSE_LOOK)
    expect(styles(house)[1]).toBe(PLAIN_LAYER)
    expect(house.innerHTML).toBe(mounted(PLAN(css), ACME_LOOK).innerHTML)
  })

  it.each([' style="background:var(--doc-surface)"', ' style="color:var(--doc-accent)"'])("draws a cell with%s without the house style", (cell) => {
    expect(styles(mounted(PLAN("", cell), HOUSE_LOOK))[1]).toBe(PLAIN_LAYER)
  })

  it("keeps the house style for rules that set no colour or background", () => {
    const shadow = mounted(PLAN("h2{font-size:18px}main[data-doc] th{padding:8px 12px}", ' style="font-weight:700"'), HOUSE_LOOK)
    expect(styles(shadow)[1]).toContain(HOUSE_STYLE_DOCUMENT_CSS)
  })

  it("switches the look when a revision adds or removes a colour", () => {
    const layer = () => styles(screen.getByTestId("output-page").shadowRoot!)[1]
    const view = render(<DocLookContext value={HOUSE_LOOK}>{pane(revisionOf(PLAN()))}</DocLookContext>)
    expect(layer()).toContain(HOUSE_STYLE_DOCUMENT_CSS)
    act(() => view.rerender(<DocLookContext value={HOUSE_LOOK}>{pane(revisionOf(PLAN("th{color:var(--doc-fg)}"), 2))}</DocLookContext>))
    expect(layer()).toBe(PLAIN_LAYER)
    act(() => view.rerender(<DocLookContext value={HOUSE_LOOK}>{pane(revisionOf(PLAN(), 3))}</DocLookContext>))
    expect(layer()).toContain(HOUSE_STYLE_DOCUMENT_CSS)
  })
})

describe("Outputs that do not change", () => {
  it.each(["email.html", "deck.html"])("mounts %s the same with and without a house style", (name) => {
    const shadowOf = (look: DocLook) => {
      const { document } = readOutputDocument(outputTemplateArtifact(name).latest_revision!.content as string)
      return mountOutput(window.document.createElement("div"), document!, document!.root, "light", "", look).innerHTML
    }
    expect(shadowOf(HOUSE_LOOK)).toBe(shadowOf(ACME_LOOK))
    expect(shadowOf(HOUSE_LOOK)).not.toContain(HOUSE_STYLE_DOCUMENT_CSS)
  })

  it("mounts a document Output without a house style with the profile layer alone", () => {
    for (const look of [undefined, ACME_LOOK]) {
      expect(styles(viewer(look))[1]).toBe(`@layer profile{\n${profileStylesheet("document")}\n}`)
      cleanup()
    }
  })
})
