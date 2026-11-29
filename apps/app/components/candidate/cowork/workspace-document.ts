// The document_v1 reader (L697: the format is retired for writes). It parses a
// stored revision for the read-only view, History and Add to chat; nothing
// edits or saves a document_v1 body.

import type {
  CandidateWorkspaceDocumentBlock,
  CandidateWorkspaceDocumentMark,
  CandidateWorkspaceDocumentV1,
} from "@/lib/aiw/types"

function record(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
}

function documentMark(value: unknown): value is CandidateWorkspaceDocumentMark {
  return record(value) &&
    (value.type === "bold" || value.type === "italic") &&
    Number.isInteger(value.start_utf16) &&
    Number.isInteger(value.end_utf16) &&
    Number(value.start_utf16) >= 0 &&
    Number(value.end_utf16) > Number(value.start_utf16)
}

function documentBlock(value: unknown): value is CandidateWorkspaceDocumentBlock {
  if (
    !record(value) ||
    typeof value.block_id !== "string" ||
    !value.block_id ||
    typeof value.text !== "string" ||
    !record(value.attributes) ||
    !Array.isArray(value.marks) ||
    !value.marks.every(documentMark)
  ) return false
  if (value.block_type === "heading") return Number.isInteger(value.attributes.level)
  if (value.block_type === "paragraph") return true
  if (value.block_type === "list_item") {
    return (value.attributes.list_type === "bullet" || value.attributes.list_type === "ordered") && Number.isInteger(value.attributes.level)
  }
  if (value.block_type === "email_header") return ["from", "to", "cc", "bcc", "subject", "date"].includes(String(value.attributes.field))
  return value.block_type === "divider" && value.text === "" && value.marks.length === 0
}

export function workspaceDocument(content: unknown): CandidateWorkspaceDocumentV1 | null {
  if (
    typeof content !== "object" ||
    content === null ||
    !("schema_version" in content) ||
    content.schema_version !== "document_v1" ||
    !("presentation_type" in content) ||
    // No stored revision uses thread or table (S4 count), so the view has no
    // renderer for them and refuses them.
    !["document", "email"].includes(String(content.presentation_type)) ||
    !("blocks" in content) ||
    !Array.isArray(content.blocks) ||
    content.blocks.length === 0 ||
    !content.blocks.every(documentBlock)
  ) {
    return null
  }
  return content as CandidateWorkspaceDocumentV1
}
