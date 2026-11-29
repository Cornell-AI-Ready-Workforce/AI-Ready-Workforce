import { describe, expect, it } from "vitest"

import {
  isDeckArtifact,
  KNOWN_FILE_EXTENSIONS,
  selectWorkspaceArtifactRenderer,
  workspaceArtifactKnownExtension,
} from "@/components/candidate/cowork/workspace-artifact-renderer"
import { served } from "@/__tests__/factories/server-format"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

function artifact(title: string, content: unknown): CandidateWorkspaceArtifact {
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: title.split(".").at(-1) ?? "text",
    title,
    status: "source",
    latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: `artifact-${title}`,
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "sha256:test",
      metadata: { path: `sources/${title}`, content_mode: "full" },
      created_by_actor: "system",
      created_from_changeset_id: null,
      created_at: "2026-08-29T12:00:00Z",
    },
    created_by_actor: "system",
    created_at: "2026-08-29T12:00:00Z",
    updated_at: "2026-08-29T12:00:00Z",
  })
}

const email: CandidateWorkspaceDocumentV1 = {
  schema_version: "document_v1",
  presentation_type: "email",
  presentation: {},
  blocks: [
    {
      block_id: "subject",
      block_type: "email_header",
      text: "Recovery Day",
      attributes: { field: "subject" },
      marks: [],
    },
  ],
}

describe("workspace artifact renderer selection", () => {
  it("renders document_v1 JSON as semantic HTML based on content, not extension", () => {
    const decision = selectWorkspaceArtifactRenderer(artifact("Dana's email", email))

    expect(decision).toEqual({ kind: "semantic_html", document: email })
  })

  it.each([
    ["guide.md", "markdown"],
    ["people.xlsx", "workbook"],
    ["sample.html", "sandboxed_html"],
  ] as const)("selects %s as %s", (title, kind) => {
    expect(selectWorkspaceArtifactRenderer(artifact(title, "content"))).toEqual({ kind })
  })

  it("selects a deck by its server format, whatever the extension", () => {
    const deck = artifact("q3-plan.html", "<main data-deck></main>")
    deck.latest_revision!.metadata = { path: "outputs/q3-plan.html", content_mode: "deck_html_v1" }

    expect(selectWorkspaceArtifactRenderer(served(deck))).toEqual({ kind: "deck" })
  })

  it("selects the Output Email to Dr. Lee (type email) with text content and no known extension as markdown", () => {
    const file = { ...artifact("Email to Dr. Lee", "# Plan"), artifact_type: "email", status: "active" }
    expect(selectWorkspaceArtifactRenderer(file)).toEqual({ kind: "markdown" })
  })

  // DESIGN.md: an Output with plain text renders as Markdown whatever type the
  // assistant chose, even where the server resolves a data format from that type.
  it.each([
    ["Rooms plan", "csv", "csv"],
    ["Rooms plan", "json", "json"],
    ["rooms.md", "json", "json"],
    ["rooms.md", "csv", "csv"],
  ] as const)("renders the Output %s of type %s (server format %s) as Markdown", (title, type, format) => {
    const file = served({ ...artifact(title, "# Rooms\n- North"), artifact_type: type, status: "active" })
    expect(file.format).toBe(format)
    expect(selectWorkspaceArtifactRenderer(file)).toEqual({ kind: "markdown" })
  })

  // The backend trims the name and the extension, so "notes. pdf" is a pdf there too.
  it("keeps the known extension of the Output notes. pdf with text content", () => {
    const file = { ...artifact("notes. pdf", "# Notes"), status: "active" }
    expect(selectWorkspaceArtifactRenderer(file)).toEqual({ kind: "raw_text" })
  })

  // The backend test pins the same list for apps/api/app/repositories/sql_store.py.
  it("pins the known file extensions", () => {
    expect(KNOWN_FILE_EXTENSIONS).toEqual(new Set([
      "md", "markdown", "txt", "csv", "tsv", "json", "html", "htm", "xml", "yaml", "yml",
      "xlsx", "xls", "pdf", "docx", "doc", "pptx", "ppt", "png", "jpg", "jpeg", "gif", "svg",
    ]))
  })

  it.each([
    ["Report v1.2.md", "md"],
    ["NOTES.PDF", "pdf"],
    ["notes.", null],
    ["Email to Dr. Lee", null],
  ] as const)("reads the known extension of %s as %s", (title, extension) => {
    expect(workspaceArtifactKnownExtension(artifact(title, "text"))).toBe(extension)
  })

  it("fails visibly instead of treating malformed declared document_v1 as raw JSON", () => {
    expect(selectWorkspaceArtifactRenderer(artifact("broken.json", {
      schema_version: "document_v1",
      presentation_type: "email",
      blocks: [],
    }))).toEqual({ kind: "invalid_semantic_document" })
  })

  // S2-2: the server's profile picks the deck pane, never the file's markup.
  it.each([
    ["deck", true],
    ["document", false],
    ["email", false],
    ["spreadsheet", false],
    [null, false],
  ] as const)("opens the deck pane for the server profile %s only", (profile, deck) => {
    const html = '<!doctype html><html data-doc-version="1" data-profile="deck"><head></head><body></body></html>'
    const file = { ...artifact("slides.html", html), format: "output_html_v1" as const, profile }
    expect(isDeckArtifact(file)).toBe(deck)
  })
})
