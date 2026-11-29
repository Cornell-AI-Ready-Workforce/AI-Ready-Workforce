/**
 * The document and spreadsheet profiles (L601-L603, owner pick variant A): a
 * document_v1 document draws from profiles/document.ts in its view and its
 * editor (S4-3), a source frame takes it as its stylesheet, and a workbook
 * or csv file draws from profiles/spreadsheet.ts under its profile root with the
 * session's look (S5-1, S5-2). The column letters and row numbers are drawn
 * nodes outside the text. output-profile-layer.test.tsx covers an output's
 * base layer (split from this file at its size limit).
 */

import { createHash } from "node:crypto"

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { documentArtifact } from "@/__tests__/factories/document-artifact"
import { ArtifactPreview } from "@/components/candidate/cowork/artifact-preview"
import { ContextSelectionSurface } from "@/components/candidate/cowork/context-selection"
import { DocLookContext } from "@/components/candidate/cowork/doc-theme-tokens"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"
import { WorkspaceDocumentView } from "@/components/candidate/cowork/workspace-document-view"
import type { DocLook } from "@/lib/aiw/cowork-session"
import { OUTPUT_ROOT_ATTRIBUTE } from "@/lib/aiw/output-html/mount"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceDocumentBlock, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

afterEach(cleanup)

const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
  font_family: "Georgia, serif",
}

const heading = (block_id: string, text: string, level: number): CandidateWorkspaceDocumentBlock =>
  ({ block_id, block_type: "heading", text, attributes: { level }, marks: [] })
const paragraph = (block_id: string, text: string): CandidateWorkspaceDocumentBlock =>
  ({ block_id, block_type: "paragraph", text, attributes: {}, marks: [] })
const documentOf = (blocks: CandidateWorkspaceDocumentBlock[]): CandidateWorkspaceDocumentV1 =>
  ({ schema_version: "document_v1", presentation_type: "document", presentation: {}, blocks })

// The Recovery Day policy and catering guide shape: org line, title, meta line.
const POLICY = documentOf([
  heading("org", "NORTHWIND SUPPLY CO. — FACILITIES", 1),
  heading("title", "Room booking policy", 2),
  paragraph("meta", "Policy F-12 · Version 3"),
  paragraph("body", "Book rooms two days ahead."),
  heading("section", "Exceptions", 2),
])
// The Recovery Day plan output's shape: a title, then the body.
const PLAN = documentOf([heading("plan", "Working Session Plan", 1), paragraph("p1", "Draft"), heading("h2", "Date", 2)])

const style = (element: Element) => getComputedStyle(element)

describe("the document profile in the document_v1 view", () => {
  it("draws a source's org line, title and meta line as the title block", () => {
    const { container } = render(<WorkspaceDocumentView document={POLICY} source />)
    const root = container.querySelector('[data-aiw-profile="document"]')!
    expect(document.head.querySelector('style[data-href="aiw-profile-document"]')?.textContent).toBe(profileStylesheet("document"))
    const [org, title, meta, body, section] = ["org", "title", "meta", "body", "section"].map((id) => root.querySelector(`[data-document-block-id="${id}"]`)!)
    expect([org.matches("h1[data-org]"), title.matches("h2[data-title]"), meta.matches("p[data-meta]")]).toEqual([true, true, true])
    expect([org, title, meta, body, section].map((node) => style(node).fontSize)).toEqual(["12px", "25px", "13px", "15px", "20px"])
    expect(style(org).color).toBe(style(meta).color)
    expect(style(meta).borderBottomWidth).toBe("1px")
    expect(style(title).borderBottomWidth).not.toBe("1px")
    expect(style(body).marginTop).toBe("24px")
    expect(style(section).marginTop).toBe("22px")
  })

  it("keeps an output's or a participant's headings: no title-block roles", () => {
    // An output that opens with an h1 then an h2: its h1 is its title.
    const output = documentArtifact(POLICY)
    const { container } = render(<FileViewerPane artifact={output} requestedTitle={output.title} loading={false} error={null} onClose={vi.fn()} />)
    expect(container.querySelector("[data-org],[data-title],[data-meta]")).toBeNull()
    const org = screen.getByRole("heading", { level: 1 })
    expect([style(org).fontSize, style(org).borderBottomWidth]).toEqual(["25px", "1px"])
    expect(style(screen.getByRole("heading", { name: "Room booking policy" })).fontSize).toBe("20px")
    cleanup()
    render(<WorkspaceDocumentView document={PLAN} />)
    const title = screen.getByRole("heading", { name: "Working Session Plan" })
    expect([style(title).fontSize, style(title).borderBottomWidth]).toEqual(["25px", "1px"])
    expect(style(screen.getByRole("heading", { name: "Date" })).fontSize).toBe("20px")
  })

  it("keeps a source's h1 as its title when no h2 follows it", () => {
    const { container } = render(<WorkspaceDocumentView document={documentOf([heading("title", "Room booking policy", 1), paragraph("meta", "Version 3"), heading("h2", "Exceptions", 2)])} source />)
    expect(container.querySelector("[data-org],[data-title],[data-meta]")).toBeNull()
    const title = screen.getByRole("heading", { level: 1 })
    expect([style(title).fontSize, style(title).borderBottomWidth]).toEqual(["25px", "1px"])
    expect(style(screen.getByText("Version 3")).fontSize).toBe("15px")
  })
})

describe("the document profile in a source frame", () => {
  it("is the source's platform stylesheet, with the look's font token", () => {
    const body = '<!DOCTYPE html><html lang="en" data-profile="document"><head><meta charset="utf-8"><title>Policy</title></head><body><h1>Policy</h1><p data-meta>Version 3</p></body></html>'
    const styles = Array.from(new DOMParser().parseFromString(buildSourceSrcdoc(body, "document", "light", ACME_LOOK)!, "text/html").head.querySelectorAll("style"), (node) => node.textContent)
    expect(styles).toContain(profileStylesheet("document"))
    expect(styles[0]).toContain("--doc-font:Georgia, serif")
    expect(profileStylesheet("document")).toContain(`[${OUTPUT_ROOT_ATTRIBUTE}]`)
  })
})

// The deployed projection: tab-separated rows under each sheet heading.
const WORKBOOK = ["## Sheet: Budget", "Line\tAmount", "Ads\t1200", "Rent\t800", "", "## Sheet: Notes", "Freeform note."].join("\n")
const sheet = (format: string, title: string) => ({
  artifact_id: `artifact-${format}`,
  title,
  status: "source",
  format,
  latest_revision: { revision_id: "revision-1", revision_number: 1, content: "", metadata: {} },
}) as unknown as CandidateWorkspaceArtifact

describe("the spreadsheet profile", () => {
  it("keeps the header row neutral and gives the active tab the look's accent", () => {
    const draw = (look?: DocLook) => {
      const { container } = render(<DocLookContext value={look}><ArtifactPreview artifact={sheet("workbook", "budget.xlsx")} content={WORKBOOK} /></DocLookContext>)
      const header = screen.getByRole("columnheader", { name: "Line" })
      const drawn = {
        root: container.querySelector('[data-aiw-profile="spreadsheet"]')!.getAttribute("style"),
        header: [style(header).backgroundColor, style(header).fontWeight, style(header).boxShadow, style(header).position, style(header).top],
        tab: style(screen.getByRole("tab", { name: "Budget" })).color,
      }
      cleanup()
      return drawn
    }
    const rd = draw()
    const acme = draw(ACME_LOOK)
    expect(rd.header).toEqual(acme.header)
    expect([rd.header[1], ...rd.header.slice(3)]).toEqual(["600", "sticky", "26px"])
    expect(rd.header[2]).toMatch(/ 0px -2px inset$/)
    expect(acme.root).toContain("--doc-accent: #c50f2d")
    expect(acme.tab).not.toBe(rd.tab)
    expect(document.head.querySelector('style[data-href="aiw-profile-spreadsheet"]')?.textContent).toBe(profileStylesheet("spreadsheet"))
  })

  it("draws column letters and row numbers outside the text and the accessibility tree", () => {
    render(<ArtifactPreview artifact={sheet("workbook", "budget.xlsx")} content={WORKBOOK} />)
    const table = screen.getByRole("table")
    expect(within(table).getAllByRole("row")).toHaveLength(3)
    expect(within(table).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["Ads", "1200", "Rent", "800"])
    expect(table.textContent).toBe("LineAmountAds1200Rent800")
    const letters = table.querySelector('[data-sheet-row="letters"]')!
    expect(letters).toHaveAttribute("aria-hidden", "true")
    expect(Array.from(letters.querySelectorAll("[data-aiw-text]"), (cell) => cell.getAttribute("data-aiw-text"))).toEqual(["A", "B"])
    expect(Array.from(table.querySelectorAll('[data-sheet="rn"][data-aiw-text]'), (cell) => cell.getAttribute("data-aiw-text"))).toEqual(["1", "2", "3"])
    expect(screen.getByRole("cell", { name: "1200" })).toHaveAttribute("data-numeric")
  })

  it("keeps column letters and row numbers out of a selection and its Add to chat quote", async () => {
    const add = vi.fn(async () => undefined)
    const source = { sourceKind: "artifact_revision", sourceId: "artifact-workbook", sourceRevisionId: "revision-1", sourceText: WORKBOOK, textNodeId: "content", selectionMode: "plain" } as const
    render(<ContextSelectionSurface source={source} onAdd={add}><ArtifactPreview artifact={sheet("workbook", "budget.xlsx")} content={WORKBOOK} /></ContextSelectionSurface>)
    const table = screen.getByRole("table")
    const all = document.createRange()
    all.selectNodeContents(table)
    expect(all.toString()).toBe("LineAmountAds1200Rent800")
    // From the row's number cell to the end of its first cell.
    const cell = screen.getByRole("cell", { name: "Ads" })
    const range = document.createRange()
    range.setStart(cell.previousElementSibling!, 0)
    range.setEnd(cell.firstChild!, 3)
    window.getSelection()!.removeAllRanges()
    window.getSelection()!.addRange(range)
    fireEvent.pointerUp(cell)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))
    await waitFor(() => expect(add).toHaveBeenCalledTimes(1))
    const start = WORKBOOK.indexOf("Ads")
    expect(add).toHaveBeenCalledWith(expect.objectContaining({
      segments: [{ text_node_id: "content", start_utf16: start, end_utf16: start + 3, quote_sha256: createHash("sha256").update("Ads").digest("hex") }],
    }))
  })
})
