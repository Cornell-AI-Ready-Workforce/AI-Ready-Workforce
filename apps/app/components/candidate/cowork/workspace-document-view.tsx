"use client"

import { Fragment } from "react"

import type {
  CandidateWorkspaceDocumentBlock,
  CandidateWorkspaceDocumentMark,
  CandidateWorkspaceDocumentV1,
} from "@/lib/aiw/types"

import { MailHeader, type EmailHeaderBlock } from "./mail-header"
import { ProfileStyle, useProfileRoot } from "./profiles/profile-root"
import { TableScroll } from "./table-scroll"

// The read-only document_v1 view. A document draws under the document profile
// root (profiles/document.ts); an email draws its header under the email
// profile root and keeps the app's body type.

// A title-block role a source's leading blocks take in the document profile.
type HeaderRole = "org" | "title" | "meta"

function textIndex(text: string, utf16OffsetValue: number): number {
  let offset = 0
  let index = 0
  for (const character of text) {
    if (offset >= utf16OffsetValue) break
    offset += character.codePointAt(0)! > 0xffff ? 2 : 1
    index += character.length
  }
  return index
}

function markedRuns(text: string, marks: CandidateWorkspaceDocumentMark[]) {
  const boundaries = new Set([0, text.length])
  for (const mark of marks) {
    boundaries.add(textIndex(text, mark.start_utf16))
    boundaries.add(textIndex(text, mark.end_utf16))
  }
  const ordered = [...boundaries].sort((left, right) => left - right)
  return ordered.slice(0, -1).map((start, index) => {
    const end = ordered[index + 1]
    const active = marks.filter(
      (mark) => textIndex(text, mark.start_utf16) <= start && textIndex(text, mark.end_utf16) >= end,
    )
    return {
      start,
      text: text.slice(start, end),
      bold: active.some((mark) => mark.type === "bold"),
      italic: active.some((mark) => mark.type === "italic"),
    }
  })
}

function MarkedText({ block }: { block: CandidateWorkspaceDocumentBlock }) {
  return markedRuns(block.text, block.marks).map((run) => {
    let content: React.ReactNode = run.text
    if (run.italic) content = <em>{content}</em>
    if (run.bold) content = <strong>{content}</strong>
    return <Fragment key={`${run.start}-${run.text}`}>{content}</Fragment>
  })
}

// The email body's heading ladder. A document takes its type from its profile.
function headingType(level: number): string {
  if (level <= 1) return "text-[25px] font-medium leading-[1.15] tracking-[-0.25px] text-[var(--color-heading)]"
  if (level === 2) return "text-[20px] font-medium leading-[1.3] text-[var(--color-heading)]"
  return "text-[18px] font-medium leading-[1.35] text-[var(--color-heading)]"
}

/** One block's element. email: the app's body type; otherwise the profile's, with the block's title-block role. */
function blockNode(block: CandidateWorkspaceDocumentBlock, email = false, role?: HeaderRole) {
  const common = { "data-document-block-id": block.block_id, ...(role ? { [`data-${role}`]: "" } : {}) }
  if (block.block_type === "heading") {
    const Heading = `h${block.attributes.level}` as keyof React.JSX.IntrinsicElements
    return <Heading {...common} className={email ? headingType(block.attributes.level) : undefined}><MarkedText block={block} /></Heading>
  }
  if (block.block_type === "paragraph") {
    return <p {...common} className={email ? "whitespace-pre-wrap text-[15px] leading-[1.6] text-[var(--color-label)]" : "whitespace-pre-wrap"}><MarkedText block={block} /></p>
  }
  if (block.block_type === "list_item") {
    return <span {...common} className="whitespace-pre-wrap"><MarkedText block={block} /></span>
  }
  if (block.block_type === "divider") return <hr {...common} className={email ? "border-[var(--color-border-default)]" : undefined} />
  return null
}

// A source's title block (owner pick Q1 C): a level-1 heading then a level-2
// heading are its org line and title, and a paragraph after them is its meta
// line. Other documents keep their headings.
function sourceRoles(blocks: CandidateWorkspaceDocumentBlock[]): Map<string, HeaderRole> {
  const [org, title, meta] = blocks
  const roles = new Map<string, HeaderRole>()
  if (org?.block_type !== "heading" || org.attributes.level !== 1 || title?.block_type !== "heading" || title.attributes.level !== 2) return roles
  roles.set(org.block_id, "org").set(title.block_id, "title")
  if (meta?.block_type === "paragraph") roles.set(meta.block_id, "meta")
  return roles
}

function DocumentBlocks({ blocks, email = false, roles }: {
  blocks: CandidateWorkspaceDocumentBlock[]
  email?: boolean
  roles?: Map<string, HeaderRole>
}) {
  const nodes: React.ReactNode[] = []
  for (let index = 0; index < blocks.length;) {
    const block = blocks[index]
    // The authored catering menu has a fixed five-field header. Other prose,
    // marked text, and rows with a different shape retain their document view.
    if (block.block_type === "paragraph" && block.marks.length === 0 && block.text === "Item · Includes · Price / person · Min. guests · Lead time") {
      const rows: CandidateWorkspaceDocumentBlock[] = []
      let end = index + 1
      while (end < blocks.length && blocks[end].block_type === "paragraph" && blocks[end].marks.length === 0 && blocks[end].text.split(" · ").length === 5) {
        rows.push(blocks[end++])
      }
      if (rows.length > 0) {
        nodes.push(
          <TableScroll key={block.block_id}>
          <table className="w-full min-w-[480px] table-fixed">
            <colgroup><col className="w-1/2" /><col className="w-[16%]" /><col className="w-[14%]" /><col className="w-1/5" /></colgroup>
            <thead><tr data-document-block-id={block.block_id}>
              {["Item · Includes", "Price / person", "Min. guests", "Lead time"].map((label, column) => (
                <th key={label} scope="col" data-numeric={column > 0 ? "" : undefined}>
                  {column > 0 ? <span className="sr-only"> · </span> : null}{label}
                </th>
              ))}
            </tr></thead>
            <tbody>{rows.map((row) => {
              const [item, includes, ...terms] = row.text.split(" · ")
              return <tr key={row.block_id} data-document-block-id={row.block_id}>
                <td><strong>{item}</strong><span className="sr-only"> · </span><p>{includes}</p></td>
                {terms.map((term, column) => <td key={column} data-numeric=""><span className="sr-only"> · </span>{term}</td>)}
              </tr>
            })}</tbody>
          </table>
          </TableScroll>,
        )
        index = end
        continue
      }
    }
    if (block.block_type !== "list_item") {
      nodes.push(<Fragment key={block.block_id}>{blockNode(block, email, roles?.get(block.block_id))}</Fragment>)
      index += 1
      continue
    }
    const listType = block.attributes.list_type
    const items: Extract<CandidateWorkspaceDocumentBlock, { block_type: "list_item" }>[] = []
    while (index < blocks.length) {
      const item = blocks[index]
      if (item.block_type !== "list_item" || item.attributes.list_type !== listType) break
      items.push(item)
      index += 1
    }
    const List = listType === "ordered" ? "ol" : "ul"
    const listClass = listType === "ordered" ? "list-decimal space-y-1 pl-6 text-[15px] leading-[1.55] text-[var(--color-label)]" : "list-disc space-y-1 pl-6 text-[15px] leading-[1.55] text-[var(--color-label)]"
    nodes.push(
      <List key={items[0].block_id} className={email ? listClass : undefined}>
        {items.map((item) => <li key={item.block_id}>{blockNode(item, email)}</li>)}
      </List>,
    )
  }
  return nodes
}

function EmailDocument({ document }: { document: CandidateWorkspaceDocumentV1 }) {
  // Read-only views hide an empty Cc, Bcc or date (DESIGN.md).
  const headers = document.blocks.filter((block): block is EmailHeaderBlock =>
    block.block_type === "email_header" && (Boolean(block.text) || !["cc", "bcc", "date"].includes(block.attributes.field)))
  const body = document.blocks.filter((block) => block.block_type !== "email_header")
  return (
    <article data-file-body="">
      <MailHeader blocks={headers} field={(block) => (
        <p data-field={block.attributes.field} data-document-block-id={block.block_id} className="whitespace-pre-wrap"><MarkedText block={block} /></p>
      )} />
      <div className="space-y-4"><DocumentBlocks blocks={body} email /></div>
    </article>
  )
}

function DocumentPage({ document, source }: { document: CandidateWorkspaceDocumentV1; source: boolean }) {
  const root = useProfileRoot("document")
  return (
    <>
      <ProfileStyle profile="document" />
      <article {...root} data-file-body="" className="rounded-[var(--radius-box)] border border-[var(--color-border-default)]">
        <DocumentBlocks blocks={document.blocks} roles={source ? sourceRoles(document.blocks) : undefined} />
      </article>
    </>
  )
}

/** source: the file is a scenario source, so its leading blocks take the title-block roles. */
export function WorkspaceDocumentView({ document, source = false }: { document: CandidateWorkspaceDocumentV1; source?: boolean }) {
  if (document.presentation_type === "email") return <EmailDocument document={document} />
  return <DocumentPage document={document} source={source} />
}
