// Pipe-table parsing shared by the two assistant markdown renderers: the chat
// reply (components/ui/prose.tsx) and the cowork file preview
// (components/ui/assistant-message-markdown.tsx).

function tableCells(line: string): string[] | null {
  const trimmed = line.trim()
  if (!trimmed.includes("|")) return null
  const inner = trimmed.replace(/^\|/, "").replace(/\|$/, "")
  const cells: string[] = []
  let cell = ""
  let escaped = false
  for (const character of inner) {
    if (escaped) {
      cell += character
      escaped = false
    } else if (character === "\\") {
      escaped = true
    } else if (character === "|") {
      cells.push(cell.trim())
      cell = ""
    } else {
      cell += character
    }
  }
  if (escaped) cell += "\\"
  cells.push(cell.trim())
  return cells.length > 1 ? cells : null
}

function isTableDivider(line: string, columnCount: number): boolean {
  const cells = tableCells(line)
  return Boolean(
    cells &&
      cells.length === columnCount &&
      cells.every((cell) => /^:?-{3,}:?$/.test(cell)),
  )
}

// A table is a header row, a divider row of the same width, and the rows after
// them that keep that width. `end` is the index of the first line after it.
export function readMarkdownTable(lines: string[], index: number) {
  const headers = tableCells(lines[index])
  const divider = lines[index + 1]
  if (!headers || divider === undefined || !isTableDivider(divider, headers.length)) return null
  const rows: string[][] = []
  let end = index + 2
  while (end < lines.length) {
    const row = tableCells(lines[end])
    if (!row || row.length !== headers.length) break
    rows.push(row)
    end += 1
  }
  return { headers, rows, end }
}
