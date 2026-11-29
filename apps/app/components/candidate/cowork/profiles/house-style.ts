// The house style (L621, L623; owner pick: style B): a scenario look's optional
// house_style (architecture/document-looks.md § House style). The platform's
// type sizes, spacing and soft grid lines stay; these rules add accent section
// headings with a rule, accent table header rows, alternate rows on
// --doc-surface, and workbook cell highlights by cell text. Every colour is a
// document token, or a highlight fill the root carries as a token for its
// theme, so a theme change needs no new stylesheet. The rules come after the
// profile stylesheet and load only when the session's look has a house style:
// on source documents and workbooks, and on document Outputs (L624).
// The source frame's modules load under plain Node, so this module has no
// runtime imports.

import type { DocLook } from "@/lib/aiw/cowork-session"
import type { ResolvedTheme } from "@/lib/theme"

export type HouseStyle = NonNullable<DocLook["house_style"]>
type CellHighlight = NonNullable<HouseStyle["cell_highlights"]>[number]

// document.ts's ROOT, written out: document.ts stays the profile's frozen base
// layer. The same scope reaches a source frame, an output's shadow root and a
// document profile root.
const DOCUMENT_ROOT = ':where([data-profile="document"],[data-aiw-profile="document"])'

// Selected text in an accent header cell: the browser's own highlight is hard to
// see on the accent fill, so the header pair swaps. The look check holds
// on-accent text on the accent fill at 4.5:1 or better, so the highlight stands
// out from the fill and the selected text reads on it in every look and theme.
const HEADER_SELECTION = "{background:var(--doc-on-accent);color:var(--doc-accent-fill)}"

/** The document rules: a document's section headings, header cells and body rows. */
export const HOUSE_STYLE_DOCUMENT_CSS = [
  `${DOCUMENT_ROOT} :is(h2:not([data-title]),[data-block="h2"]){padding-bottom:4px;border-bottom:1px solid var(--doc-accent);color:var(--doc-accent)}`,
  `${DOCUMENT_ROOT} th{background:var(--doc-accent-fill);color:var(--doc-on-accent);box-shadow:none}`,
  `${DOCUMENT_ROOT} :is(th,th *)::selection${HEADER_SELECTION}`,
  `${DOCUMENT_ROOT} tbody > tr:nth-child(even) > td{background:var(--doc-surface)}`,
].join("\n")

// The server's limit on cell_highlights: one fill rule per possible index.
const MAX_HIGHLIGHTS = 12
const fillToken = (index: number) => `--hs-fill-${index}`

// A spreadsheet profile root with a house style. Row numbers and column letters
// carry data-sheet, so no rule here reaches them.
const SHEET_ROOT = '[data-aiw-profile="spreadsheet"][data-house-style]'
const BODY_CELL = ':is(td:not([data-sheet]),[role="cell"])'
const SHEET_HEADER = `${SHEET_ROOT} [data-sheet-row="header"] > :is(th,[role="columnheader"]):not([data-sheet])`

/**
 * The spreadsheet rules. A table with a highlighted cell keeps every body row
 * on the page colour, so the highlights read alone. Each rule names a single colour,
 * so the frozen first column stays opaque when the sheet scrolls sideways.
 */
export const HOUSE_STYLE_SPREADSHEET_CSS = [
  `${SHEET_HEADER}{background:var(--doc-accent-fill);color:var(--doc-on-accent);font-weight:700;box-shadow:none}`,
  `:is(${SHEET_HEADER},${SHEET_HEADER} *)::selection${HEADER_SELECTION}`,
  // Grid sheets: the letters row, the header row, then the body rows.
  `${SHEET_ROOT} [role="table"]:not(:has([data-hl])) > [role="row"]:nth-child(2n+4) > [role="cell"]{background:var(--doc-surface)}`,
  `${SHEET_ROOT} table:not(:has([data-hl])) > tbody > tr:nth-child(even) > td:not([data-sheet]){background:var(--doc-surface)}`,
  `${SHEET_ROOT} ${BODY_CELL}[data-hl="accent"]{color:var(--doc-accent);font-weight:700}`,
  ...Array.from({ length: MAX_HIGHLIGHTS }, (_, index) => `${SHEET_ROOT} ${BODY_CELL}[data-hl="${index}"]{background:var(${fillToken(index)})}`),
].join("\n")

/** The highlight fills for the theme, as tokens on the spreadsheet root. */
export function houseStyleTokens(theme: ResolvedTheme, houseStyle: HouseStyle): Record<`--${string}`, string> {
  const rules = houseStyle.cell_highlights ?? []
  return Object.fromEntries(rules.flatMap((rule, index) => (rule.fill ? [[fillToken(index), rule.fill[theme]]] : [])))
}

function matches(rule: CellHighlight, text: string): boolean {
  return rule.match === "equals" ? text === rule.text : text.startsWith(rule.text)
}

/**
 * A body cell's data-hl value: "accent" or the fill rule's index for the first
 * rule whose text matches the cell's trimmed text, case-sensitive; none when no
 * rule matches or the session has no house style.
 */
export function cellHighlight(houseStyle: HouseStyle | null | undefined, text: string): string | undefined {
  const rules = houseStyle?.cell_highlights ?? []
  const trimmed = text.trim()
  const index = rules.findIndex((rule) => matches(rule, trimmed))
  if (index < 0) return undefined
  return rules[index].accent_text ? "accent" : String(index)
}
