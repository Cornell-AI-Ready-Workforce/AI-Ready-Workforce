// The frontend format registry's data half (architecture/workspace-formats.md
// § Frontend registry): for each server format ID, which draft adapter edits
// it and how Add to chat anchors a selection. The React half (each format's
// Work view and History body) is registry.tsx. The server decides the format;
// nothing here reads content_mode, schema_version or an extension.

import type { WorkspaceFormat } from "@/lib/aiw/workspace-artifact-types"

/**
 * The in-place editor and its draft adapter. text: the text editor (a string
 * body); deck: the deck_html_v1 editor; output: the output_html_v1
 * type-on-page editor. null: no editor (document_v1 is read-only, L697).
 */
export type FormatDraftKind = "text" | "deck" | "output"

/**
 * How Add to chat anchors a selection. text_node: an element id and UTF-16
 * offsets (document blocks and data-id elements); plain: offsets into the
 * whole string body; quote: the selected text and its hash (source_html_v1).
 */
export type FormatAnchor = "text_node" | "plain" | "quote"

export type FormatSpec = {
  draft: FormatDraftKind | null
  anchor: FormatAnchor | null
}

export const FORMAT_SPECS: Readonly<Record<WorkspaceFormat, FormatSpec>> = {
  text: { draft: "text", anchor: "plain" },
  csv: { draft: "text", anchor: "plain" },
  json: { draft: "text", anchor: "plain" },
  // A string workbook body edits as text; the server's read_only keeps ordinary workbook files from saving.
  workbook: { draft: "text", anchor: "plain" },
  html_text: { draft: "text", anchor: "plain" },
  binary: { draft: null, anchor: "plain" },
  // Retired for writes (L697): stored documents stay readable and selectable.
  document_v1: { draft: null, anchor: "text_node" },
  deck_html_v1: { draft: "deck", anchor: "text_node" },
  output_html_v1: { draft: "output", anchor: "text_node" },
  source_html_v1: { draft: null, anchor: "quote" },
  // A purged body has nothing to edit or select.
  purged_unknown: { draft: null, anchor: null },
}

export function formatSpec(format: WorkspaceFormat): FormatSpec {
  return FORMAT_SPECS[format]
}
