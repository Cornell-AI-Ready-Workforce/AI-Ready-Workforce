import type {
  CandidateWorkspaceArtifact,
  CandidateWorkspaceDocumentV1,
} from "@/lib/aiw/types"

import { workspaceDocument } from "./workspace-document"

// The statuses that make a file an Output, as opposed to a Source.
export const OUTPUT_STATUSES = new Set(["active", "candidate_owned", "generated_evidence"])

export type WorkspaceArtifactRendererDecision =
  | { kind: "semantic_html"; document: CandidateWorkspaceDocumentV1 }
  | { kind: "invalid_semantic_document" }
  | { kind: "markdown" }
  | { kind: "workbook" }
  | { kind: "csv" }
  | { kind: "sandboxed_html" }
  | { kind: "deck" }
  | { kind: "raw_text" }
  | { kind: "output" }
  | { kind: "source" }
  | { kind: "purged" }

export function workspaceArtifactPath(artifact: CandidateWorkspaceArtifact): string {
  const path = artifact.latest_revision?.metadata.path
  return typeof path === "string" && path.trim() ? path : artifact.title
}

export function workspaceArtifactExtension(artifact: CandidateWorkspaceArtifact): string {
  const path = workspaceArtifactPath(artifact)
  const extension = path.split(".").at(-1)?.trim().toLowerCase()
  return extension && extension !== path.toLowerCase()
    ? extension
    : artifact.artifact_type.trim().toLowerCase()
}

// The backend keeps the same list in apps/api/app/content/file_extensions.py on
// purpose; a test on each side pins it.
export const KNOWN_FILE_EXTENSIONS: ReadonlySet<string> = new Set([
  "md", "markdown", "txt", "csv", "tsv", "json", "html", "htm", "xml", "yaml", "yml",
  "xlsx", "xls", "pdf", "docx", "doc", "pptx", "ppt", "png", "jpg", "jpeg", "gif", "svg",
])

// The text after the last dot counts as an extension only when it is a known
// one, so "Email to Dr. Lee" and "Plan v1.2" have none. Like the backend, it
// trims the name and the extension, so "notes. pdf" is a pdf.
export function workspaceArtifactKnownExtension(artifact: CandidateWorkspaceArtifact): string | null {
  const path = workspaceArtifactPath(artifact).trim()
  const dot = path.lastIndexOf(".")
  if (dot < 0) return null
  const suffix = path.slice(dot + 1).trim().toLowerCase()
  return KNOWN_FILE_EXTENSIONS.has(suffix) ? suffix : null
}

// L148: an Output with text content and no known extension, or a .md one,
// renders as Markdown and saves as a string, whatever type the assistant chose.
// The backend applies the same rule to a plain-string save. Sources keep their
// old view.
export function isMarkdownTextOutput(artifact: CandidateWorkspaceArtifact): boolean {
  const extension = workspaceArtifactKnownExtension(artifact)
  return (
    OUTPUT_STATUSES.has(artifact.status) &&
    (extension === null || extension === "md" || extension === "markdown") &&
    typeof artifact.latest_revision?.content === "string"
  )
}

// The server's deck profile (a deck_html_v1 deck or an output_html_v1 deck):
// the file pane opens at half the workspace width.
export function isDeckArtifact(artifact: CandidateWorkspaceArtifact): boolean {
  return artifact.profile === "deck"
}

// The server's format decides the renderer for structured files. A string or
// data body keeps the DESIGN.md rule (L148): Markdown for a .md file, and for
// an Output with plain text and no known extension or a .md one, whatever type
// the assistant chose; otherwise the extension (or the type) picks the view.
export function selectWorkspaceArtifactRenderer(
  artifact: CandidateWorkspaceArtifact,
): WorkspaceArtifactRendererDecision {
  switch (artifact.format) {
    case "deck_html_v1":
      return { kind: "deck" }
    case "output_html_v1":
      return { kind: "output" }
    case "source_html_v1":
      return { kind: "source" }
    case "purged_unknown":
      return { kind: "purged" }
    case "document_v1": {
      const content = artifact.latest_revision?.content
      const document = workspaceDocument(content)
      if (document) return { kind: "semantic_html", document }
      // A body that declares schema_version document_v1 and fails it is an
      // error. A content-mode marker on a body without schema_version (which
      // the backend accepts) keeps the data rule and shows as text.
      const declared = typeof content === "object" && content !== null &&
        "schema_version" in content && content.schema_version === "document_v1"
      return declared ? { kind: "invalid_semantic_document" } : dataRenderer(artifact)
    }
    case "text":
    case "csv":
    case "json":
    case "workbook":
    case "html_text":
    case "binary":
      return dataRenderer(artifact)
  }
}

function dataRenderer(artifact: CandidateWorkspaceArtifact): WorkspaceArtifactRendererDecision {
  const extension = workspaceArtifactExtension(artifact)
  if (extension === "md" || extension === "markdown" || isMarkdownTextOutput(artifact)) return { kind: "markdown" }
  if (extension === "xlsx" || extension === "xls") return { kind: "workbook" }
  if (extension === "csv") return { kind: "csv" }
  if (extension === "html" || extension === "htm") return { kind: "sandboxed_html" }
  return { kind: "raw_text" }
}
