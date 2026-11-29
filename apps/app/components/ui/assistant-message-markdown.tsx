"use client"

import { CheckIcon as Check, CopyIcon as Copy } from "lucide-react"
import { Button } from "@/components/ui/button"
import { useTransientFlag } from "@/hooks/use-transient-flag"

// Renders markdown text in the cowork file preview (artifact-preview.tsx):
// headings, lists, tables, inline emphasis and fenced code blocks. Each code
// block has a copy button.

type Segment =
  | { type: "text"; key: string; content: string }
  | { type: "code"; key: string; language: string | null; code: string }

type SourceLine = {
  text: string
  offset: number
}

function splitLinesWithOffsets(content: string): SourceLine[] {
  let offset = 0
  return content.split(/\r?\n/).map((text) => {
    const line = { text, offset }
    offset += text.length + 1
    return line
  })
}

function splitSegments(content: string): Segment[] {
  const segments: Segment[] = []
  let textLines: string[] = []
  let textOffset: number | null = null
  let codeLines: string[] | null = null
  let codeLanguage: string | null = null
  let codeOffset: number | null = null
  let codeIndent = 0

  const flushText = () => {
    if (textLines.length > 0) {
      const text = textLines.join("\n")
      segments.push({ type: "text", key: `text-${textOffset ?? 0}-${text.length}`, content: text })
      textLines = []
      textOffset = null
    }
  }

  for (const { text: line, offset } of splitLinesWithOffsets(content)) {
    if (codeLines === null) {
      // The model often indents a fence inside a list item, so the fence
      // markers tolerate leading whitespace and the block is dedented by the
      // opening fence's indent.
      const fence = line.match(/^(\s*)```(\S*)\s*$/)
      if (fence) {
        flushText()
        codeLines = []
        codeLanguage = fence[2] || null
        codeOffset = offset
        codeIndent = fence[1].length
      } else {
        textOffset ??= offset
        textLines.push(line)
      }
    } else if (/^\s*```\s*$/.test(line)) {
      const code = codeLines.join("\n")
      segments.push({ type: "code", key: `code-${codeOffset ?? offset}-${code.length}`, language: codeLanguage, code })
      codeLines = null
      codeLanguage = null
      codeOffset = null
      codeIndent = 0
    } else {
      codeLines.push(line.slice(Math.min(codeIndent, line.length - line.trimStart().length)))
    }
  }

  if (codeLines !== null) {
    // Unterminated fence — render what arrived as code rather than dropping it.
    const code = codeLines.join("\n")
    segments.push({ type: "code", key: `code-${codeOffset ?? 0}-${code.length}`, language: codeLanguage, code })
  } else {
    flushText()
  }

  return segments
}

type InlineMarkdownPart = {
  text: string
  emphasis: "plain" | "strong" | "italic"
  offset: number
}

function parseInlineMarkdown(text: string) {
  const parts: InlineMarkdownPart[] = []
  let cursor = 0

  while (cursor < text.length) {
    const strongStart = text.indexOf("**", cursor)
    const italicStart = text.indexOf("*", cursor)
    const hasItalicStart = italicStart !== -1 && text.slice(italicStart, italicStart + 2) !== "**"
    const markerStart =
      strongStart === -1
        ? hasItalicStart
          ? italicStart
          : -1
        : hasItalicStart
          ? Math.min(strongStart, italicStart)
          : strongStart

    if (markerStart === -1) {
      parts.push({ text: text.slice(cursor), emphasis: "plain", offset: cursor })
      break
    }

    const isStrong = text.slice(markerStart, markerStart + 2) === "**"
    const marker = isStrong ? "**" : "*"
    const contentStart = markerStart + marker.length
    const markerEnd = text.indexOf(marker, contentStart)
    if (
      markerEnd === -1 ||
      markerEnd === contentStart ||
      text[contentStart] === " " ||
      text[markerEnd - 1] === " "
    ) {
      parts.push({ text: text.slice(cursor, contentStart), emphasis: "plain", offset: cursor })
      cursor = contentStart
      continue
    }

    if (markerStart > cursor) {
      parts.push({ text: text.slice(cursor, markerStart), emphasis: "plain", offset: cursor })
    }

    parts.push({
      text: text.slice(contentStart, markerEnd),
      emphasis: isStrong ? "strong" : "italic",
      offset: markerStart,
    })
    cursor = markerEnd + marker.length
  }

  return parts
}

function InlineMarkdown({ text }: { text: string }) {
  return parseInlineMarkdown(text).map((part) => {
    const key = `${part.emphasis}-${part.offset}-${part.text}`
    if (part.emphasis === "strong") {
      return (
        <strong key={key} className="font-semibold text-[var(--ops-text)]">
          {part.text}
        </strong>
      )
    }

    if (part.emphasis === "italic") {
      return (
        <em key={key} className="italic">
          {part.text}
        </em>
      )
    }

    return <span key={key}>{part.text}</span>
  })
}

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

function withOccurrenceKeys<T>(values: T[], identity: (value: T) => string) {
  const counts = new Map<string, number>()
  return values.map((value) => {
    const base = identity(value)
    const occurrence = (counts.get(base) ?? 0) + 1
    counts.set(base, occurrence)
    return { key: `${base}-${occurrence}`, value }
  })
}

function MarkdownTable({ headers, rows }: { headers: string[]; rows: string[][] }) {
  const keyedHeaders = withOccurrenceKeys(headers, (header) => `header-${header}`)
  const keyedRows = withOccurrenceKeys(rows, (row) => `row-${row.join("|")}`)
  return (
    <div className="max-w-full overflow-auto ops-scroll-region scrollbar-thin scrollbar-thumb-[var(--ops-border-strong)] scrollbar-track-transparent">
      <table className="w-max min-w-full border-collapse text-left text-[14px]">
        <thead>
          <tr className="border-b border-[var(--ops-border)]">
            {keyedHeaders.map(({ key, value: header }) => (
              <th
                key={key}
                scope="col"
                className="whitespace-nowrap bg-[var(--ops-surface-muted)] px-3 py-2 text-[12px] font-medium uppercase tracking-[0.05em] text-[var(--ops-text-muted)]"
              >
                <InlineMarkdown text={header} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {keyedRows.map(({ key, value: row }) => (
            <tr key={key} className="border-b border-[var(--ops-border)] last:border-b-0">
              {keyedHeaders.map((header, cellIndex) => (
                <td key={header.key} className="whitespace-nowrap px-3 py-2 text-[var(--ops-text)]">
                  <InlineMarkdown text={row[cellIndex] ?? ""} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function TextSegment({ content }: { content: string }) {
  const lines = splitLinesWithOffsets(content)
  const elements = []
  const listItemClasses = [
    "ml-4 list-disc",
    "ml-8 list-disc",
    "ml-12 list-disc",
    "ml-16 list-disc",
  ] as const

  for (let index = 0; index < lines.length; index += 1) {
    const { text: line, offset } = lines[index]
    const bullet = line.match(/^(\s*)[-*–•] /)
    const headers = tableCells(line)
    if (headers && lines[index + 1] && isTableDivider(lines[index + 1].text, headers.length)) {
      const rows: string[][] = []
      let rowIndex = index + 2
      while (rowIndex < lines.length) {
        const row = tableCells(lines[rowIndex].text)
        if (!row || row.length !== headers.length) break
        rows.push(row)
        rowIndex += 1
      }
      elements.push(
        <MarkdownTable key={`table-${offset}`} headers={headers} rows={rows} />,
      )
      index = rowIndex - 1
      continue
    }

    if (line.startsWith("### ")) {
      elements.push(
            <h4 key={`h-${offset}`} className="text-[15px] font-semibold text-[var(--ops-text)]">
              <InlineMarkdown text={line.slice(4)} />
            </h4>,
      )
    } else if (line.startsWith("## ")) {
      elements.push(
            <h3 key={`h-${offset}`} className="text-[16px] font-semibold text-[var(--ops-text)]">
              <InlineMarkdown text={line.slice(3)} />
            </h3>,
      )
    } else if (line.startsWith("# ")) {
      elements.push(
            <h2 key={`h-${offset}`} className="text-[17px] font-semibold text-[var(--ops-text)]">
              <InlineMarkdown text={line.slice(2)} />
            </h2>,
      )
    } else if (bullet) {
      const indentDepth = Math.min(Math.floor(bullet[1].length / 2), 3)
      elements.push(
            <li key={`li-${offset}`} className={listItemClasses[indentDepth]}>
              <InlineMarkdown text={line.slice(bullet[0].length)} />
            </li>,
      )
    } else if (line.trim().length === 0) {
      elements.push(<div key={`blank-${offset}`} className="h-1" aria-hidden="true" />)
    } else {
      elements.push(
          <p key={`p-${offset}`}>
            <InlineMarkdown text={line} />
          </p>,
      )
    }
  }

  return <div className="space-y-2">{elements}</div>
}

function CodeBlock({ code, language }: { code: string; language: string | null }) {
  const [copied, markCopied] = useTransientFlag(2000)

  const copyCode = async () => {
    try {
      await navigator.clipboard.writeText(code)
      markCopied()
    } catch {
      // Clipboard access denied — leave the button label unchanged.
    }
  }

  return (
    <div className="overflow-hidden rounded-[6px] border border-[var(--ops-border)] bg-[var(--ops-surface-muted)]">
      <div className="flex items-center justify-between gap-2 border-b border-[var(--ops-border)] py-1 pl-3 pr-1">
        <span className="font-mono text-[12px] text-[var(--ops-text-subtle)]">
          {language ?? "code"}
        </span>
        <Button
          size="sm"
          variant="ghost"
          className="h-6 gap-1 px-2 text-[12px] text-[var(--ops-text-subtle)]"
          onClick={copyCode}
          aria-label={copied ? "Copied" : "Copy code"}
        >
          {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
      <pre className="overflow-x-auto px-3 py-2">
        <code className="font-mono text-[14px] leading-relaxed text-[var(--ops-text)]">{code}</code>
      </pre>
    </div>
  )
}

export function AssistantMessageMarkdown({ content }: { content: string }) {
  const segments = splitSegments(content)

  return (
    <div className="space-y-2">
      {segments.map((segment) =>
        segment.type === "code" ? (
          <CodeBlock key={segment.key} code={segment.code} language={segment.language} />
        ) : (
          <TextSegment key={segment.key} content={segment.content} />
        ),
      )}
    </div>
  )
}
