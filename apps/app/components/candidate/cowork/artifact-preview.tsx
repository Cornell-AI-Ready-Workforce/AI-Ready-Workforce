"use client"

import { createContext, type ReactNode, use, useDeferredValue, useId, useMemo, useRef, useState } from "react"

import { useTheme } from "@/components/theme-control"
import { AssistantMessageMarkdown } from "@/components/ui/assistant-message-markdown"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useMountEffect } from "@/hooks/use-mount-effect"
import { parseWorkbook, type WorkbookSheetBlock } from "@/lib/aiw/cowork-workbook"
import { startPerformanceMeasurement, type PerformanceMeasurement } from "@/lib/aiw/performance"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

import { DocLookContext } from "./doc-theme-tokens"
import { cellHighlight, HOUSE_STYLE_SPREADSHEET_CSS, type HouseStyle, houseStyleTokens } from "./profiles/house-style"
import { ProfileStyle, useProfileRoot } from "./profiles/profile-root"
import { TableScroll } from "./table-scroll"
import { selectWorkspaceArtifactRenderer } from "./workspace-artifact-renderer"

const HTML_PREVIEW_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:"
const RENDERED_CONTROL_CHARACTER = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g

function sanitizeRenderedText(content: string): string {
  return content
    .replace(/^[^\S\r\n]*\u007f(?=[^\S\r\n])/gm, "•")
    .replace(/^[^\S\r\n]*\u007f/gm, "• ")
    .replace(RENDERED_CONTROL_CHARACTER, " ")
}

function sanitizeSourceDisplayText(content: string): string {
  return content
    .replace(/^([^\S\r\n]*)\u007f(?=[^\S\r\n])/gm, "$1-")
    .replace(/^([^\S\r\n]*)\u007f/gm, "$1- ")
    .replace(RENDERED_CONTROL_CHARACTER, " ")
}

function parseCsv(content: string): string[][] {
  if (!content) return []
  const rows: string[][] = []
  let row: string[] = []
  let cell = ""
  let quoted = false
  let justEndedRow = false
  for (let index = 0; index < content.length; index += 1) {
    const character = content[index]
    if (character === '"') {
      if (quoted && content[index + 1] === '"') {
        cell += '"'
        index += 1
      } else {
        quoted = !quoted
      }
      justEndedRow = false
    } else if (character === "," && !quoted) {
      row.push(cell)
      cell = ""
      justEndedRow = false
    } else if ((character === "\n" || character === "\r") && !quoted) {
      if (character === "\r" && content[index + 1] === "\n") index += 1
      row.push(cell)
      rows.push(row)
      row = []
      cell = ""
      justEndedRow = true
    } else {
      cell += character
      justEndedRow = false
    }
  }
  if (!justEndedRow || row.length > 0 || cell.length > 0) {
    row.push(cell)
    rows.push(row)
  }
  return rows
}

const NUMERIC = /^\s*[-+]?\d[\d,]*(?:\.\d+)?%?\s*$/

// A column's letter as a spreadsheet names it: A to Z, then AA.
function columnLetter(index: number): string {
  let letter = ""
  for (let rest = index + 1; rest > 0; rest = Math.floor((rest - 1) / 26)) letter = String.fromCharCode(65 + ((rest - 1) % 26)) + letter
  return letter
}

// The column letters and row numbers are drawn nodes (profiles/spreadsheet.ts):
// empty, hidden from assistive technology, their words CSS generated content.
function drawn(text: string) {
  return { "aria-hidden": true, "data-aiw-text": text }
}

// The house style this spreadsheet root draws: the session's, on a source file
// only. Outputs do not take it yet (L623).
const SheetHouseStyleContext = createContext<HouseStyle | undefined>(undefined)

// A workbook or csv file under the spreadsheet profile root, which carries the
// document tokens and the session's look. On a source file, a look with a
// house style also marks the root, adds its highlight fills for the theme as
// tokens, and loads the house style's spreadsheet rules (profiles/house-style.ts).
function SpreadsheetRoot({ source, children }: { source: boolean; children: ReactNode }) {
  const root = useProfileRoot("spreadsheet")
  const { resolved } = useTheme()
  const look = use(DocLookContext)
  const houseStyle = source ? look?.house_style : undefined
  const house = houseStyle ? { "data-house-style": "", style: { ...root.style, ...houseStyleTokens(resolved, houseStyle) } } : {}
  return (
    <SheetHouseStyleContext value={houseStyle}>
      <ProfileStyle profile="spreadsheet" />
      {houseStyle ? <style href="aiw-house-style-spreadsheet" precedence="default">{HOUSE_STYLE_SPREADSHEET_CSS}</style> : null}
      <div {...root} {...house} data-file-body="" className="rounded-[var(--radius-box)] border border-[var(--color-border-default)]">{children}</div>
    </SheetHouseStyleContext>
  )
}

// A body cell's highlight under the root's house style; none without one.
function useCellHighlight(): (text: string) => string | undefined {
  const houseStyle = use(SheetHouseStyleContext)
  return (text) => cellHighlight(houseStyle, text)
}

function CsvTable({ content }: { content: string }) {
  const highlight = useCellHighlight()
  const [headers = [], ...rows] = parseCsv(content)
  if (headers.length === 0) return <pre className="font-mono text-[14px]">No content.</pre>
  return (
    <TableScroll>
      <table className="w-max min-w-full">
        <thead>
          <tr data-sheet-row="letters" aria-hidden="true">
            <th data-sheet="rn" />
            {headers.map((header, index) => <th key={`${header}-${index}`} {...drawn(columnLetter(index))} />)}
          </tr>
          <tr data-sheet-row="header">
            <th data-sheet="rn" {...drawn("1")} />
            {headers.map((header, index) => (
              <th key={`${header}-${index}`} scope="col">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, rowIndex) => (
            <tr key={`${row.join("|")}-${rowIndex}`}>
              <td data-sheet="rn" {...drawn(String(rowIndex + 2))} />
              {headers.map((header, cellIndex) => {
                const value = row[cellIndex] ?? ""
                return (
                  <td key={`${header}-${cellIndex}`} data-numeric={NUMERIC.test(value) ? "" : undefined} data-hl={highlight(value)}>
                    {value}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </TableScroll>
  )
}

function sandboxedHtmlDocument(content: string): string {
  const policy = HTML_PREVIEW_CSP.replaceAll('"', "&quot;")
  return `<meta http-equiv="Content-Security-Policy" content="${policy}">${content}`
}

function RawTextPreview({ content }: { content: string }) {
  return (
    <pre className="min-h-48 max-w-full overflow-auto whitespace-pre rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-[var(--color-surface-subtle)] p-4 font-mono text-[14px] leading-[1.55] text-[var(--color-body)] ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
      {content || "No content."}
    </pre>
  )
}

// The sheet table is a CSS grid with explicit ARIA table roles: subgrid keeps
// every row aligned to the shared max-content columns under a sticky header.
// Rows must NOT get content-visibility windowing — its layout containment
// forces a would-be subgrid to compute to `none`, collapsing the row's column
// alignment (and Chromium drops contained off-screen cells from the
// accessibility tree). Large sheets stay responsive via the per-content parse
// cache and active-sheet-only rendering instead.

function TsvTable({ rows }: { rows: string[][] }) {
  const highlight = useCellHighlight()
  const columnCount = rows.reduce((max, row) => Math.max(max, row.length), 0)
  if (columnCount === 0) return null
  const [headers = [], ...bodyRows] = rows
  const columns = Array.from({ length: columnCount }, (_, index) => index)
  return (
    <TableScroll>
      <div
        role="table"
        className="grid w-max min-w-full"
        style={{ gridTemplateColumns: `repeat(${columnCount + 1}, max-content)` }}
      >
        <div role="row" data-sheet-row="letters" aria-hidden="true" className="col-span-full grid grid-cols-subgrid">
          <div data-sheet="rn" />
          {columns.map((column) => <div key={column} data-sheet="letter" {...drawn(columnLetter(column))} />)}
        </div>
        <div role="row" data-sheet-row="header" className="col-span-full grid grid-cols-subgrid">
          <div data-sheet="rn" {...drawn("1")} />
          {columns.map((column) => (
            <div key={column} role="columnheader">
              {headers[column] ?? ""}
            </div>
          ))}
        </div>
        {bodyRows.map((row, rowIndex) => (
          <div
            key={`${row.join("\t")}-${rowIndex}`}
            role="row"
            className="col-span-full grid grid-cols-subgrid"
          >
            <div data-sheet="rn" {...drawn(String(rowIndex + 2))} />
            {columns.map((column) => {
              const value = row[column] ?? ""
              return (
                <div key={column} role="cell" data-numeric={NUMERIC.test(value) ? "" : undefined} data-hl={highlight(value)}>
                  {value}
                </div>
              )
            })}
          </div>
        ))}
      </div>
    </TableScroll>
  )
}

function SheetBlocks({ blocks }: { blocks: WorkbookSheetBlock[] }) {
  return (
    <div className="space-y-3">
      {blocks.map((block, index) =>
        block.kind === "tsv" ? (
          <TsvTable key={`tsv-${index}-${block.rows[0]?.join("\t") ?? ""}`} rows={block.rows} />
        ) : block.content.trim() ? (
          <AssistantMessageMarkdown key={`text-${index}-${block.content.length}`} content={sanitizeRenderedText(block.content)} />
        ) : null,
      )}
    </div>
  )
}

function SheetSkeleton() {
  return (
    <div role="status" aria-label="Loading sheet" className="space-y-2">
      {Array.from({ length: 6 }, (_, index) => (
        <Skeleton key={index} className="h-8 w-full rounded-[var(--radius-control)]" />
      ))}
    </div>
  )
}

// The sheet tabs are a spreadsheet strip under the sheet (owner pick 1A,
// 15 Oct 2026). These classes lay the strip out; the spreadsheet profile draws
// it, joins it to a sheet that ends in its table, and gives the active tab the
// accent.
const SHEET_TAB_STRIP_CLASS =
  "h-auto w-full flex-wrap items-stretch justify-start gap-0 py-0 group-data-horizontal/tabs:h-auto"
const SHEET_TAB_CLASS =
  "h-auto flex-none rounded-none border-0 border-r px-4 py-0"

// Only the active sheet is rendered (never every sheet at once), the workbook is
// parsed once and cached by content (switching sheet tabs never re-parses), the
// selected tab flips synchronously via the controlled strip, and the incoming
// sheet shows a skeleton until React paints the deferred table.
function SheetWorkbook({ content, source }: { content: string; source: boolean }) {
  const { preamble, sheets } = useMemo(() => parseWorkbook(content), [content])
  const baseId = useId()
  const firstKey = sheets[0]?.key ?? ""
  const [activeKey, setActiveKey] = useState(firstKey)
  const paintedKey = useDeferredValue(activeKey)
  // The latest sheet switch and the sheet it shows (lib/aiw/performance). A
  // newer switch, or the workbook leaving the screen, cancels it.
  const sheetMeasurement = useRef<{ key: string; measurement: PerformanceMeasurement } | null>(null)
  useMountEffect(() => () => sheetMeasurement.current?.measurement.end("cancelled"))
  if (sheets.length === 0) return <RawTextPreview content={content} />
  const selectedKey = sheets.some((sheet) => sheet.key === activeKey) ? activeKey : firstKey
  const paintedSheet = sheets.find((sheet) => sheet.key === paintedKey) ?? sheets[0]
  const painting = selectedKey !== paintedSheet.key
  const tabId = (key: string) => `${baseId}-tab-${key}`
  const panelId = `${baseId}-panel`
  // A switch ends once the chosen sheet's table, not its skeleton, is on
  // screen. A callback ref on the panel, which that commit changes.
  const endSheetMeasurement = (node: HTMLDivElement | null) => {
    const switched = sheetMeasurement.current
    if (node && !painting && switched?.key === paintedSheet.key) switched.measurement.endAfterPaint("ok")
  }
  return (
    <SpreadsheetRoot source={source}>
    <div className="space-y-3">
      {preamble.trim() ? <AssistantMessageMarkdown content={sanitizeRenderedText(preamble)} /> : null}
      <div>
        {/* Labelled by the selected (incoming) tab, not the deferred one, so the
            skeleton never carries the previous sheet's name. */}
        <div ref={endSheetMeasurement} id={panelId} role="tabpanel" aria-labelledby={tabId(selectedKey)} className="workbook-sheet-panel min-h-0">
          {painting ? <SheetSkeleton /> : <SheetBlocks blocks={paintedSheet.blocks} />}
        </div>
        <Tabs
          value={selectedKey}
          onValueChange={(value) => {
            sheetMeasurement.current?.measurement.end("cancelled")
            const measurement = startPerformanceMeasurement("workspace.sheet")
            sheetMeasurement.current = measurement ? { key: String(value), measurement } : null
            setActiveKey(String(value))
          }}
          className="workbook-sheet-tabs mt-2 gap-0"
        >
          <TabsList aria-label="Workbook sheets" className={SHEET_TAB_STRIP_CLASS}>
            {sheets.map((sheet) => (
              <TabsTrigger className={SHEET_TAB_CLASS} key={sheet.key} id={tabId(sheet.key)} value={sheet.key} aria-controls={panelId}>{sheet.name}</TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
      </div>
    </div>
    </SpreadsheetRoot>
  )
}

export function ArtifactPreview({
  artifact,
  content,
  markdownSource = false,
}: {
  artifact: CandidateWorkspaceArtifact
  content: string
  markdownSource?: boolean
}) {
  const renderer = selectWorkspaceArtifactRenderer(artifact)
  if (renderer.kind === "markdown") {
    return markdownSource
      ? <RawTextPreview content={sanitizeSourceDisplayText(content)} />
      : <AssistantMessageMarkdown content={sanitizeRenderedText(content)} />
  }
  const source = artifact.status === "source" || artifact.status === "read_only"
  if (renderer.kind === "workbook") return <SheetWorkbook key={artifact.artifact_id} content={content} source={source} />
  if (renderer.kind === "csv") return <SpreadsheetRoot source={source}><CsvTable content={content} /></SpreadsheetRoot>
  if (renderer.kind === "sandboxed_html") {
    return (
      <iframe
        title={`Preview ${artifact.title}`}
        sandbox=""
        srcDoc={sandboxedHtmlDocument(content)}
        referrerPolicy="no-referrer"
        className="min-h-[28rem] w-full rounded-[var(--radius-box)] border border-[var(--color-border-default)] bg-white"
      />
    )
  }
  return <RawTextPreview content={content} />
}
