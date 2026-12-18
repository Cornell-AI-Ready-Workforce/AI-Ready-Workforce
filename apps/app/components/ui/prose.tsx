// Prose — renders an assistant message body (Cowork Workspace — Build Spec,
// §"Assistant message" .prose). A deliberately small line-based renderer for
// the subset assistant turns use: paragraphs, ordered/unordered lists, pipe
// tables, **bold**, and inline `code`. Label text at the variant's scale below, bold 600 in
// heading color, inline code in an accent tint with tabular figures.

import { Fragment, type ReactNode } from "react"

import { readMarkdownTable } from "@/lib/markdown-table"

type InlinePart = {
  kind: "text" | "strong" | "code"
  text: string
  offset: number
}

/** Split a line into plain / **bold** / `code` runs. */
function parseInline(text: string): InlinePart[] {
  const parts: InlinePart[] = []
  const pattern = /(\*\*[^*]+?\*\*|`[^`]+?`)/g
  let cursor = 0

  for (const match of text.matchAll(pattern)) {
    const marker = match[0]
    const offset = match.index ?? cursor
    if (offset > cursor) {
      parts.push({ kind: "text", text: text.slice(cursor, offset), offset: cursor })
    }
    if (marker.startsWith("**") && marker.endsWith("**")) {
      parts.push({ kind: "strong", text: marker.slice(2, -2), offset })
    } else {
      parts.push({ kind: "code", text: marker.slice(1, -1), offset })
    }
    cursor = offset + marker.length
  }

  if (cursor < text.length) {
    parts.push({ kind: "text", text: text.slice(cursor), offset: cursor })
  }

  return parts
}

function InlineProse({ text }: { text: string }): ReactNode {
  return parseInline(text).map((part) => {
    const key = `${part.kind}-${part.offset}-${part.text}`
    if (part.kind === "strong") {
      return (
        <strong key={key} className="font-semibold text-[var(--color-heading)]">
          {part.text}
        </strong>
      )
    }
    if (part.kind === "code") {
      return (
        <code
          key={key}
          className="rounded-[var(--radius-control)] bg-[var(--color-accent-tint)] px-1 py-0.5 font-mono text-[14px] tabular-nums text-[var(--color-accent)]"
        >
          {part.text}
        </code>
      )
    }
    return <Fragment key={key}>{part.text}</Fragment>
  })
}

type Block =
  | { kind: "p"; key: string; text: string }
  | { kind: "h"; key: string; level: 1 | 2 | 3; text: string }
  | { kind: "ol" | "ul"; key: string; items: Array<{ key: string; text: string }> }
  | { kind: "table"; key: string; headers: string[]; rows: Array<{ key: string; cells: string[] }> }

function parseBlocks(body: string): Block[] {
  const blocks: Block[] = []
  let list: Extract<Block, { kind: "ol" | "ul" }> | null = null
  let offset = 0

  const flushList = () => {
    if (list) {
      blocks.push(list)
      list = null
    }
  }

  const lines = body.split(/\r?\n/)
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index]
    const lineOffset = offset
    offset += line.length + 1
    const table = readMarkdownTable(lines, index)
    if (table) {
      flushList()
      const rows = table.rows.map((cells, row) => ({ key: `tr-${index + 2 + row}`, cells }))
      blocks.push({ kind: "table", key: `table-${lineOffset}`, headers: table.headers, rows })
      for (const consumed of lines.slice(index + 1, table.end)) offset += consumed.length + 1
      index = table.end - 1
      continue
    }
    const ordered = line.match(/^\s*\d+\.\s+(.*)$/)
    const unordered = line.match(/^\s*[-*]\s+(.*)$/)
    const heading = line.match(/^(#{1,3})\s+(.*)$/)

    if (ordered) {
      if (list?.kind !== "ol") {
        flushList()
        list = { kind: "ol", key: `ol-${lineOffset}`, items: [] }
      }
      list.items.push({ key: `ol-item-${lineOffset}`, text: ordered[1] })
    } else if (unordered) {
      if (list?.kind !== "ul") {
        flushList()
        list = { kind: "ul", key: `ul-${lineOffset}`, items: [] }
      }
      list.items.push({ key: `ul-item-${lineOffset}`, text: unordered[1] })
    } else if (heading) {
      flushList()
      blocks.push({ kind: "h", key: `h-${lineOffset}`, level: heading[1].length as 1 | 2 | 3, text: heading[2] })
    } else if (line.trim() === "") {
      flushList()
    } else {
      flushList()
      blocks.push({ kind: "p", key: `p-${lineOffset}`, text: line.trim() })
    }
  }
  flushList()
  return blocks
}

// A column of numbers aligns right (DESIGN.md § Inputs and tables). A number
// may carry a sign (the Unicode minus too), a currency symbol and a percent
// sign ("$1,250", "−5", "12%"). A cell with letters ("45 min", "12 Jan",
// "12B") is text. A dash or empty cell is a placeholder: it does not stop the
// column aligning right, but a column of placeholders alone stays left.
const NUMERIC_CELL = /^[-+−]?[$€£¥]?\d[\d,]*(?:\.\d+)?%?$/
const PLACEHOLDER_CELL = /^[-–—]?$/

function numericColumns(headers: string[], rows: Array<{ cells: string[] }>): boolean[] {
  return headers.map((_, column) => {
    const values = rows.map(({ cells }) => cells[column].replaceAll("**", "")).filter((cell) => !PLACEHOLDER_CELL.test(cell))
    return values.length > 0 && values.every((cell) => NUMERIC_CELL.test(cell))
  })
}

// Cells wrap between words, not inside them; a table wider than the reply
// scrolls sideways inside its own box.
function ProseTable({ block }: { block: Extract<Block, { kind: "table" }> }) {
  const numeric = numericColumns(block.headers, block.rows)
  const align = (column: number) => (numeric[column] ? "text-right" : "text-left")
  return (
    <div className="max-w-full overflow-x-auto rounded-[var(--radius-card)] border border-[var(--color-border-default)]">
      <table className="min-w-full border-collapse text-[14px] leading-[1.5] wrap-normal tabular-nums">
        <thead>
          <tr className="border-b border-[var(--color-border-default)]">
            {block.headers.map((header, column) => (
              <th
                key={`th-${column}`}
                scope="col"
                className={`px-3 py-2 align-bottom font-semibold text-[var(--color-heading)] ${align(column)}`}
              >
                <InlineProse text={header} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {block.rows.map((row) => (
            <tr key={row.key} className="border-b border-[var(--color-border-default)] last:border-b-0">
              {row.cells.map((cell, column) => (
                <td key={`${row.key}-${column}`} className={`px-3 py-2 align-top ${align(column)}`}>
                  <InlineProse text={cell} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const HEADING_SIZE: Record<1 | 2 | 3, string> = {
  1: "text-[18px]",
  2: "text-[17px]",
  3: "text-[16px]",
}

// `workspace` is the workspace assistant chat. `report` is the feedback chat
// drawer at the steps report's text scale (owner pick, 5 Oct 2026). It also sets
// a paragraph that is only a quoted message in its own block, like the example
// message in the report cards; the drawer bubble is the subtle surface, so the
// block uses the card surface. Prose renders Assistant text only, so it wraps
// with overflow-wrap: anywhere, as the chat thread does: a long link breaks
// inside itself only when it cannot fit on a line, and its full width does not
// widen the reply's box (the feedback drawer's bubble) past its column.
type ProseVariant = "workspace" | "report"

const VARIANT_CLASS: Record<ProseVariant, string> = {
  workspace: "gap-3 text-[17px] leading-[1.65]",
  report: "gap-2 text-[14px] leading-[1.5]",
}

// Exactly one balanced quoted span, straight or curly, with no double quote inside.
const QUOTE_ONLY_PATTERN = /^(?:"[^"“”]+"|“[^"“”]+”)$/

export function Prose({ body, variant = "workspace" }: { body: string; variant?: ProseVariant }) {
  const blocks = parseBlocks(body)
  return (
    <div className={`flex flex-col ${VARIANT_CLASS[variant]} wrap-anywhere tabular-nums text-[var(--color-label)]`}>
      {blocks.map((block) => {
        if (block.kind === "h") {
          const Tag = (`h${block.level + 2}`) as "h3" | "h4" | "h5"
          return (
            <Tag key={block.key} className={`${HEADING_SIZE[block.level]} font-semibold text-[var(--color-heading)]`}>
              <InlineProse text={block.text} />
            </Tag>
          )
        }
        if (block.kind === "table") return <ProseTable key={block.key} block={block} />
        if (block.kind === "ol") {
          return (
            <ol key={block.key} className="flex list-decimal flex-col gap-2 pl-5 tabular-nums">
              {block.items.map((item) => (
                <li key={item.key} className="pl-1">
                  <InlineProse text={item.text} />
                </li>
              ))}
            </ol>
          )
        }
        if (block.kind === "ul") {
          return (
            <ul key={block.key} className="flex list-disc flex-col gap-2 pl-5">
              {block.items.map((item) => (
                <li key={item.key} className="pl-1">
                  <InlineProse text={item.text} />
                </li>
              ))}
            </ul>
          )
        }
        if (block.kind === "p") {
          const quoteBlock = variant === "report" && QUOTE_ONLY_PATTERN.test(block.text)
          return (
            <p
              key={block.key}
              className={quoteBlock ? "rounded-[var(--radius-control)] bg-[var(--color-surface-card)] px-2 py-1.5" : undefined}
            >
              <InlineProse text={block.text} />
            </p>
          )
        }
        return null
      })}
    </div>
  )
}
