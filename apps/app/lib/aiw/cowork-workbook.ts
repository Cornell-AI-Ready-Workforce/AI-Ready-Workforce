// xlsx/xls arrive as a text projection: one "## Sheet: <name>" heading per
// worksheet, followed by the worksheet's rows. The deployed pilot family emits
// TAB-separated rows (first row = header); some projections use pipe-delimited
// (markdown-style) tables instead. Split on the headings; anything before the
// first heading is a preamble we keep rather than drop. A projection with no
// heading isn't a workbook — the caller falls back to raw text.
//
// Parsing lives here (not in the viewer component) so the viewer can memoize a
// single parse per workbook: the whole projection is split into sheets AND each
// sheet is split into blocks in one pass, cached by content, so switching sheet
// tabs never re-parses.
const WORKBOOK_SHEET_HEADING = /^##\s+Sheet:\s*(.*)$/

// Within a sheet, a contiguous run of tab-bearing lines is a TSV table (first
// row is the header); every other line is passed through the markdown renderer,
// which keeps pipe tables, headings, and prose intact. Nothing is dropped.
export type WorkbookSheetBlock =
  | { kind: "tsv"; rows: string[][] }
  | { kind: "text"; content: string }

export type WorkbookSheet = { key: string; name: string; blocks: WorkbookSheetBlock[] }

export type ParsedWorkbook = { preamble: string; sheets: WorkbookSheet[] }

function splitSheetBlocks(body: string): WorkbookSheetBlock[] {
  const blocks: WorkbookSheetBlock[] = []
  let tsvRows: string[][] | null = null
  let textLines: string[] | null = null
  const flushText = () => {
    if (textLines) blocks.push({ kind: "text", content: textLines.join("\n") })
    textLines = null
  }
  const flushTsv = () => {
    if (tsvRows) blocks.push({ kind: "tsv", rows: tsvRows })
    tsvRows = null
  }
  for (const line of body.split(/\r?\n/)) {
    if (line.includes("\t")) {
      flushText()
      tsvRows ??= []
      tsvRows.push(line.split("\t"))
    } else {
      flushTsv()
      textLines ??= []
      textLines.push(line)
    }
  }
  flushText()
  flushTsv()
  return blocks
}

export function parseWorkbook(content: string): ParsedWorkbook {
  const preambleLines: string[] = []
  const sheets: WorkbookSheet[] = []
  let current: { name: string; lines: string[] } | null = null
  const flush = () => {
    if (!current) return
    sheets.push({
      key: `sheet-${sheets.length}`,
      name: current.name || `Sheet ${sheets.length + 1}`,
      blocks: splitSheetBlocks(current.lines.join("\n")),
    })
  }
  for (const line of content.split(/\r?\n/)) {
    const heading = WORKBOOK_SHEET_HEADING.exec(line)
    if (heading) {
      flush()
      current = { name: heading[1].trim(), lines: [] }
    } else if (current) {
      current.lines.push(line)
    } else {
      preambleLines.push(line)
    }
  }
  flush()
  return { preamble: preambleLines.join("\n"), sheets }
}
