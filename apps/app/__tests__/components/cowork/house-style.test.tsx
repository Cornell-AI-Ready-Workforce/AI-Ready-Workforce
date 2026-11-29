/**
 * The house style (L621, L623; owner pick: style B): a look's optional
 * house_style draws accent section headings, accent header rows, alternate rows
 * on --doc-surface and workbook cell highlights by cell text, from
 * profiles/house-style.ts (architecture/document-looks.md § House style). A
 * session without one draws as before. Workbook and csv Outputs do not take it;
 * document Outputs do (house-style-output.test.tsx, L624).
 */

import { act, cleanup, render, screen, within } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"

import { ArtifactPreview } from "@/components/candidate/cowork/artifact-preview"
import { DocLookContext, docTokenDeclarations, docTokenValues } from "@/components/candidate/cowork/doc-theme-tokens"
import { profileStylesheet } from "@/components/candidate/cowork/profiles"
import {
  cellHighlight,
  HOUSE_STYLE_DOCUMENT_CSS,
  HOUSE_STYLE_SPREADSHEET_CSS,
  type HouseStyle,
} from "@/components/candidate/cowork/profiles/house-style"
import { buildSourceSrcdoc } from "@/components/candidate/cowork/source-frame-document"
import type { DocLook } from "@/lib/aiw/cowork-session"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"
import { setThemePreference, THEME_STORAGE_KEY } from "@/lib/theme"

afterEach(() => {
  cleanup()
  window.localStorage.removeItem(THEME_STORAGE_KEY)
})

const ACME_LOOK: DocLook = {
  light: { "doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff" },
  dark: { "doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8" },
  font_family: "Arial, Helvetica, sans-serif",
}
const HOUSE_STYLE: HouseStyle = {
  cell_highlights: [
    { match: "equals", text: "PTO", fill: { light: "#f8cbad", dark: "#5e3a22" } },
    { match: "starts_with", text: "TRAVEL", fill: { light: "#ffe699", dark: "#554612" } },
    { match: "starts_with", text: "NEW HIRE START", accent_text: true },
  ],
}
const HOUSE_LOOK: DocLook = { ...ACME_LOOK, house_style: HOUSE_STYLE }

const style = (element: Element) => getComputedStyle(element)
// jsdom resolves the tokens: the computed colour of a hex value.
const rgb = (hex: string) => `rgb(${[1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16)).join(", ")})`
const stylesOf = (srcdoc: string) =>
  Array.from(new DOMParser().parseFromString(srcdoc, "text/html").head.querySelectorAll("style"), (node) => node.textContent)

const SOURCE = '<!DOCTYPE html><html lang="en" data-profile="document"><head><meta charset="utf-8"><title>Plan</title></head><body><h1>Plan</h1></body></html>'

describe("cellHighlight", () => {
  it("compares the trimmed cell text, case-sensitive, and the first matching rule wins", () => {
    expect(cellHighlight(HOUSE_STYLE, " PTO ")).toBe("0")
    expect(cellHighlight(HOUSE_STYLE, "pto")).toBeUndefined()
    expect(cellHighlight(HOUSE_STYLE, "PTO days per person")).toBeUndefined()
    expect(cellHighlight(HOUSE_STYLE, "TRAVEL - Chicago")).toBe("1")
    expect(cellHighlight(HOUSE_STYLE, "Travel - Chicago")).toBeUndefined()
    expect(cellHighlight(HOUSE_STYLE, "NEW HIRE START: Dana")).toBe("accent")
    const overlapping: HouseStyle = { cell_highlights: [{ match: "starts_with", text: "PT", accent_text: true }, ...HOUSE_STYLE.cell_highlights!] }
    expect(cellHighlight(overlapping, "PTO")).toBe("accent")
    expect(cellHighlight({}, "PTO")).toBeUndefined()
    expect(cellHighlight(undefined, "PTO")).toBeUndefined()
  })
})

describe("the house style in a source frame", () => {
  it("adds the document rules after the profile for a document source only", () => {
    const styles = stylesOf(buildSourceSrcdoc(SOURCE, "document", "light", HOUSE_LOOK)!)
    expect(styles.slice(1)).toEqual([profileStylesheet("document"), HOUSE_STYLE_DOCUMENT_CSS])
    // Both themes stay in the token stylesheet, so aiw:theme switches every house-style colour.
    expect(styles[0]).toContain(`:root[data-theme="dark"]{${docTokenDeclarations("dark", HOUSE_LOOK)}}`)
    expect(HOUSE_STYLE_DOCUMENT_CSS.match(/#[0-9a-f]{3,6}\b/gi)).toBeNull()
    for (const profile of ["email", null] as const) {
      expect(stylesOf(buildSourceSrcdoc(SOURCE, profile, "light", HOUSE_LOOK)!)).not.toContain(HOUSE_STYLE_DOCUMENT_CSS)
    }
  })

  it("draws nothing new without a house style: the srcdoc is the house-style one without its rules", () => {
    for (const theme of ["light", "dark"] as const) {
      const plain = buildSourceSrcdoc(SOURCE, "document", theme, ACME_LOOK)!
      expect(plain).not.toContain(HOUSE_STYLE_DOCUMENT_CSS)
      expect(buildSourceSrcdoc(SOURCE, "document", theme, HOUSE_LOOK)!.replace(`<style>${HOUSE_STYLE_DOCUMENT_CSS}</style>`, "")).toBe(plain)
    }
  })
})

// The Acme calendar: a grid with highlights, then a Code / Meaning table, one sheet.
const WORKBOOK = [
  "## Sheet: Calendar",
  "Name\tMon\tTue",
  "Ana\tPTO\tTRAVEL - Chicago",
  "Ben\tNEW HIRE START\tPTO days per person",
  "Cy\tOffice\tOffice",
  "",
  "Code\tMeaning",
  "Office\tIn the office",
  "Remote\tAt home",
].join("\n")
const sheet = (format: string, title: string, status = "source") => ({
  artifact_id: `artifact-${format}`,
  title,
  status,
  format,
  latest_revision: { revision_id: "revision-1", revision_number: 1, content: "", metadata: {} },
}) as unknown as CandidateWorkspaceArtifact
const drawWorkbook = (look: DocLook, content = WORKBOOK, format = "workbook", status = "source") =>
  render(<DocLookContext value={look}><ArtifactPreview artifact={sheet(format, `calendar.${format === "csv" ? "csv" : "xlsx"}`, status)} content={content} /></DocLookContext>).container

describe("the house style on a workbook", () => {
  it("marks each matching body cell and only body cells", () => {
    const root = drawWorkbook(HOUSE_LOOK).querySelector('[data-aiw-profile="spreadsheet"]')!
    expect(root).toHaveAttribute("data-house-style", "")
    const [grid, codes] = screen.getAllByRole("table")
    const marks = (table: HTMLElement) => within(table).getAllByRole("cell").map((cell) => cell.getAttribute("data-hl"))
    expect(marks(grid)).toEqual([null, "0", "1", null, "accent", null, null, null, null])
    expect(marks(codes)).toEqual([null, null, null, null])
    expect(root.querySelectorAll('[data-hl]:is([data-sheet],[role="columnheader"])')).toHaveLength(0)
    expect(document.head.querySelector('style[data-href="aiw-house-style-spreadsheet"]')?.textContent).toBe(HOUSE_STYLE_SPREADSHEET_CSS)
  })

  it("switches the highlight fills with the theme, with no reload", () => {
    const root = drawWorkbook(HOUSE_LOOK).querySelector<HTMLElement>('[data-aiw-profile="spreadsheet"]')!
    act(() => setThemePreference("dark"))
    expect([root.style.getPropertyValue("--hs-fill-0"), root.style.getPropertyValue("--hs-fill-1"), root.style.getPropertyValue("--doc-accent-fill")]).toEqual(["#5e3a22", "#554612", "#6b1d25"])
    expect(HOUSE_STYLE_SPREADSHEET_CSS.match(/#[0-9a-f]{3,6}\b/gi)).toBeNull()
  })

  it.each([
    ["a grid sheet", "## Sheet: Calendar\nCode\tName\nPTO\tAna\nOffice\tBen", "workbook"],
    ["a csv file", "Code,Name\nPTO,Ana\nOffice,Ben\n", "csv"],
  ])("keeps a highlighted cell in the frozen first column sticky in its fill, in %s", (_name, content, format) => {
    drawWorkbook(HOUSE_LOOK, content, format)
    const cell = within(screen.getByRole("table")).getByRole("cell", { name: "PTO" })
    expect(cell.previousElementSibling).toHaveAttribute("data-sheet", "rn")
    expect([style(cell).position, style(cell).left, style(cell).backgroundColor]).toEqual(["sticky", "40px", rgb("#f8cbad")])
  })

  it("adds no text node, element or role: the render equals the plain one without the highlight attributes", () => {
    // useId differs between the two renders.
    const html = (container: HTMLElement) => container.innerHTML.replaceAll(/_r_\w+_/g, "id")
    const plain = html(drawWorkbook(ACME_LOOK))
    cleanup()
    const house = drawWorkbook(HOUSE_LOOK)
    const root = house.querySelector<HTMLElement>("[data-house-style]")!
    for (const cell of house.querySelectorAll("[data-hl]")) cell.removeAttribute("data-hl")
    root.removeAttribute("data-house-style")
    for (const token of ["--hs-fill-0", "--hs-fill-1"]) root.style.removeProperty(token)
    expect(html(house)).toBe(plain)
  })

  it("draws a session without a house style exactly as before", () => {
    const container = drawWorkbook(ACME_LOOK)
    expect(container.querySelectorAll("[data-house-style],[data-hl]")).toHaveLength(0)
    expect(container.querySelector('[data-aiw-profile="spreadsheet"]')!.getAttribute("style")).not.toContain("--hs-")
  })
})

describe("outputs", () => {
  it.each([
    ["a workbook", "workbook", WORKBOOK],
    ["a csv", "csv", "Code,Name\nPTO,Ana\nOffice,Ben\nRemote,Cy\n"],
  ])("draw %s Output without the house style", (_name, format, content) => {
    const container = drawWorkbook(HOUSE_LOOK, content, format, "candidate_owned")
    expect(container.querySelector('[data-aiw-profile="spreadsheet"]')!.getAttribute("style")).not.toContain("--hs-")
    expect(container.querySelectorAll("[data-house-style],[data-hl]")).toHaveLength(0)
    expect(screen.getAllByRole("cell", { name: "PTO" }).length).toBeGreaterThan(0)
  })
})

describe("selected text in a header cell", () => {
  // The header pair swapped: the browser's own highlight is hard to see on the accent fill.
  const SELECTION = "::selection{background:var(--doc-on-accent);color:var(--doc-accent-fill)}"
  const selectors = (css: string) => css.split("\n").filter((rule) => rule.includes("::selection")).map((rule) => {
    expect(rule.endsWith(SELECTION)).toBe(true)
    return rule.slice(0, -SELECTION.length)
  })
  const luminance = (hex: string) => {
    const [r, g, b] = [1, 3, 5].map((start) => parseInt(hex.slice(start, start + 2), 16) / 255).map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b
  }
  const ratio = (first: string, second: string) => {
    const [light, dark] = [luminance(first), luminance(second)].sort((a, b) => b - a)
    return (light + 0.05) / (dark + 0.05)
  }

  it("reaches a document's header cells and their contents, not body cells", () => {
    const [selector, ...more] = selectors(HOUSE_STYLE_DOCUMENT_CSS)
    expect(more).toEqual([])
    const page = new DOMParser().parseFromString('<html data-profile="document"><body><h2>Week</h2><table><thead><tr><th>Name <b>first</b></th></tr></thead><tbody><tr><td>Ana <b>B</b></td></tr></tbody></table></body></html>', "text/html")
    expect(["th", "th b", "td", "td b", "h2"].map((part) => page.querySelector(part)!.matches(selector))).toEqual([true, true, false, false, false])
  })

  it("reaches a workbook's header cells, not body cells, column letters or row numbers", () => {
    const [selector, ...more] = selectors(HOUSE_STYLE_SPREADSHEET_CSS)
    expect(more).toEqual([])
    const root = drawWorkbook(HOUSE_LOOK).querySelector('[data-aiw-profile="spreadsheet"]')!
    const headers = root.querySelectorAll('[data-sheet-row="header"] > :is(th,[role="columnheader"]):not([data-sheet])')
    expect(headers.length).toBeGreaterThan(0)
    for (const header of headers) expect(header.matches(selector)).toBe(true)
    expect(root.querySelectorAll(`:is(td,[role="cell"],[data-sheet]):is(${selector})`)).toHaveLength(0)
  })

  it.each(["light", "dark"] as const)("stands out from the fill at 3:1 and reads at 4.5:1 in %s", (theme) => {
    for (const look of [ACME_LOOK, undefined]) {
      const tokens = docTokenValues(theme, look)
      const [highlight, fill, text] = [tokens["--doc-on-accent"], tokens["--doc-accent-fill"], tokens["--doc-accent-fill"]]
      expect(ratio(highlight, fill)).toBeGreaterThanOrEqual(3)
      expect(ratio(text, highlight)).toBeGreaterThanOrEqual(4.5)
    }
  })
})
