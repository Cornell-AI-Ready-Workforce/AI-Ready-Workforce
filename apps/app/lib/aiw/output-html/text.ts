// output_html_text.py: output_text_v1 extraction and its single Markdown
// rendering. The rendered page shows the same text, in the same order, as
// renderOutputMarkdown. The head title and the system-owned email date are
// not on the page, so the Markdown leaves them out.

import { strip } from "@/lib/aiw/html-contract/characters"

import { rowGroups } from "./elements"
import { REQUIRED_EMAIL_FIELDS } from "./rules"
import { descendants, elementChildren, flattenText, type OutputElement } from "./tree"

export type TextItem = { id: string | null; text: string }
export type TableCell = TextItem & { header: boolean; column: number; colspan: number; rowspan: number }
export type TableRow = { id: string | null; group: number; cells: TableCell[] }
export type TableNode = { kind: "table"; rows: TableRow[] }
export type OutputTextNode =
  | (TextItem & { kind: "heading"; level: number })
  | (TextItem & { kind: "paragraph" })
  | (TextItem & { kind: "quote" })
  | { kind: "list"; ordered: boolean; items: TextItem[] }
  | TableNode
  | { kind: "chart"; chart: string | null; caption: TextItem; table: TableNode }
  | { kind: "figure"; caption: TextItem }
  | { kind: "slide"; number: number; id: string | null; layout: string | null; body: OutputTextNode[]; notes: TextItem | null }
export type OutputTextV1 = {
  version: "output_text_v1"
  profile: string | null
  title: string
  fields: Array<TextItem & { name: string | null }> | null
  body: OutputTextNode[]
}

const HEADINGS: ReadonlyMap<string, number> = new Map([["h1", 1], ["h2", 2], ["h3", 3], ["h4", 4]])
const FIELD_LABELS: ReadonlyMap<string, string> = new Map([["from", "From"], ["to", "To"], ["cc", "Cc"], ["bcc", "Bcc"], ["subject", "Subject"]])

function textItem(node: OutputElement): TextItem {
  return { id: node.attributes.get("data-id") ?? null, text: flattenText(node) }
}

// Rows carry their row group; cells their logical column from the HTML table
// algorithm. colspan is kept; rowspan stops at the end of its row group.
function tableNode(table: OutputElement): TableNode {
  const rows: TableRow[] = []
  rowGroups(table).forEach((group, number) => {
    const occupied = new Set<string>()
    group.forEach((row, index) => {
      const cells: TableCell[] = []
      let column = 0
      for (const cell of elementChildren(row)) {
        while (occupied.has(`${index},${column}`)) column += 1
        const colspan = Number(cell.attributes.get("colspan") ?? "1")
        const rowspan = Math.min(Number(cell.attributes.get("rowspan") ?? "1"), group.length - index)
        for (let down = 1; down < rowspan; down += 1) {
          for (let across = 0; across < colspan; across += 1) occupied.add(`${index + down},${column + across}`)
        }
        cells.push({ ...textItem(cell), header: cell.tag === "th", column, colspan, rowspan })
        column += colspan
      }
      rows.push({ id: row.attributes.get("data-id") ?? null, group: number, cells })
    })
  })
  return { kind: "table", rows }
}

// Text nodes in document order; structural wrappers add no node.
function textNodes(container: OutputElement): OutputTextNode[] {
  const nodes: OutputTextNode[] = []
  for (const child of elementChildren(container)) {
    const { tag } = child
    const level = HEADINGS.get(tag)
    if (level !== undefined) {
      nodes.push({ kind: "heading", ...textItem(child), level })
    } else if (tag === "p" || tag === "blockquote") {
      nodes.push(tag === "p" ? { kind: "paragraph", ...textItem(child) } : { kind: "quote", ...textItem(child) })
    } else if (tag === "ul" || tag === "ol") {
      nodes.push({ kind: "list", ordered: tag === "ol", items: elementChildren(child).map(textItem) })
    } else if (tag === "table") {
      nodes.push(tableNode(child))
    } else if (tag === "figure") {
      const caption = textItem(elementChildren(child).find((node) => node.tag === "figcaption")!)
      if (child.attributes.has("data-chart")) {
        const table = [...descendants(child)].find((node) => node.tag === "table")!
        nodes.push({ kind: "chart", chart: child.attributes.get("data-chart") ?? null, caption, table: tableNode(table) })
      } else {
        nodes.push({ kind: "figure", caption })
      }
    } else if (["div", "section", "header", "footer"].includes(tag)) {
      for (const node of textNodes(child)) nodes.push(node)
    }
  }
  return nodes
}

/** Projects a validated tree to output_text_v1; each text element appears once. */
export function extractOutputText(root: OutputElement): OutputTextV1 {
  const profile = root.attributes.get("data-profile") ?? null
  const [head, body] = elementChildren(root)
  const main = elementChildren(body).find((node) => node.tag === "main")!
  const title = elementChildren(head).find((node) => node.tag === "title")
  let fields: OutputTextV1["fields"] = null
  let content: OutputTextNode[]
  if (profile === "email") {
    const [header, section] = elementChildren(main)
    fields = elementChildren(header).map((field) => ({ name: field.attributes.get("data-field") ?? null, ...textItem(field) }))
    content = textNodes(section)
  } else if (profile === "deck") {
    content = elementChildren(main).map((slide) => {
      const notes = elementChildren(slide).find((node) => node.tag === "aside")
      return {
        kind: "slide" as const, number: Number(slide.attributes.get("data-slide")), id: slide.attributes.get("data-id") ?? null,
        layout: slide.attributes.get("data-layout") ?? null, body: textNodes(slide), notes: notes ? textItem(notes) : null,
      }
    })
  } else {
    content = textNodes(main)
  }
  return { version: "output_text_v1", profile, title: title ? flattenText(title) : "", fields, body: content }
}

const line = (text: string) => text.replaceAll("\n", " ")

// A pipe table on logical columns. Spanned and covered positions stay empty;
// only the first row is padded to the table width, so output stays within the span area.
function renderTable(table: TableNode): string | null {
  const { rows } = table
  if (rows.length === 0) return null
  const covered = new Map<number, Set<number>>()
  const grid: string[][] = []
  rows.forEach((row, index) => {
    const starts = new Map(row.cells.map((cell) => [cell.column, cell.text.replaceAll("\\", "\\\\").replaceAll("|", "\\|").replaceAll("\n", " ")]))
    const ends = [...row.cells.map((cell) => cell.column + cell.colspan), ...[...(covered.get(index) ?? [])].map((column) => column + 1)]
    grid.push(Array.from({ length: ends.reduce((widest, end) => Math.max(widest, end), 0) }, (_, column) => starts.get(column) ?? ""))
    for (const cell of row.cells) {
      for (let down = 1; down < cell.rowspan; down += 1) {
        const set = covered.get(index + down) ?? new Set<number>()
        for (let column = cell.column; column < cell.column + cell.colspan; column += 1) set.add(column)
        covered.set(index + down, set)
      }
    }
  })
  const width = grid.reduce((widest, cells) => Math.max(widest, cells.length), 0)
  while (grid[0].length < width) grid[0].push("")
  const lines = grid.map((cells) => `| ${cells.join(" | ")} |`)
  lines.splice(1, 0, `| ${Array.from({ length: width }, () => "---").join(" | ")} |`)
  return lines.join("\n")
}

function blocks(nodes: readonly OutputTextNode[], headingOffset = 0): string[] {
  const found: Array<string | null> = []
  for (const node of nodes) {
    if (node.kind === "heading") {
      const level = Math.min(node.level + headingOffset, 6)
      found.push(strip(node.text) ? `${"#".repeat(level)} ${line(node.text)}` : null)
    } else if (node.kind === "paragraph") {
      found.push(node.text)
    } else if (node.kind === "quote") {
      found.push(node.text.split("\n").map((text) => `>${text ? ` ${text}` : ""}`).join("\n"))
    } else if (node.kind === "list") {
      found.push(node.items.map((item, index) => {
        const prefix = node.ordered ? `${index + 1}. ` : "- "
        return prefix + item.text.replaceAll("\n", `\n${" ".repeat(prefix.length)}`)
      }).join("\n"))
    } else if (node.kind === "table") {
      found.push(renderTable(node))
    } else if (node.kind === "chart" || node.kind === "figure") {
      found.push(node.caption.text)
      if (node.kind === "chart") found.push(renderTable(node.table))
    } else {
      found.push(`## Slide ${node.number}`)
      for (const block of blocks(node.body, 2)) found.push(block)
      if (node.notes !== null && strip(node.notes.text)) found.push(`Notes: ${node.notes.text}`)
    }
  }
  return found.filter((block): block is string => block !== null && strip(block) !== "")
}

/** Formats one output_text_v1 object; it never reads the HTML again. */
export function renderOutputMarkdown(text: OutputTextV1): string {
  const found: string[] = []
  // An empty Cc or Bcc field adds no line; it stays in fields (output-html-v1.md § Profiles).
  const fields = (text.fields ?? []).filter((field) => REQUIRED_EMAIL_FIELDS.includes(field.name ?? "") || strip(field.text))
  if (fields.length > 0) {
    found.push(fields.map((field) => `${FIELD_LABELS.get(field.name ?? "") ?? ""}: ${line(field.text)}`).join("\n"))
  }
  for (const block of blocks(text.body)) found.push(block)
  return found.join("\n\n")
}
