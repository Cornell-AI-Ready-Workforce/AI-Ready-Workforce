import { readdirSync, readFileSync } from "node:fs"
import path from "node:path"

import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { readOutputDocument } from "@/components/candidate/cowork/formats/output/output-document"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"

afterEach(cleanup)

// The templates a new output file starts from (apps/api/app/resources/output_templates).
const DIRECTORY = path.resolve(__dirname, "../../../../api/app/resources/output_templates")
const TEMPLATES = readdirSync(DIRECTORY).filter((name) => name.endsWith(".html")).sort()

describe("the output templates", () => {
  it("are the document, email and deck templates", () => {
    expect(TEMPLATES).toEqual(["deck.html", "document.html", "email.html"])
  })

  it.each(TEMPLATES)("%s validates through the browser mirror in its own profile", (name) => {
    const html = readFileSync(path.join(DIRECTORY, name), "utf8")
    const read = readOutputDocument(html)
    expect(read.rule).toBeNull()
    expect(read.document!.profile).toBe(name.replace(".html", ""))
    // A file made from it is stored canonical; no ops give back those bytes.
    const canonical = read.document!.canonical
    expect(applyOutputOps(canonical, [])).toEqual({ canonical, rule: null })
    expect(readOutputDocument(canonical).document!.canonical).toBe(canonical)
  })

  it.each(TEMPLATES)("%s renders in the Work view from its validated tree", (name) => {
    const html = readFileSync(path.join(DIRECTORY, name), "utf8")
    const template = served({
      artifact_id: `artifact-${name}`,
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_type: "html",
      title: name,
      status: "active",
      latest_revision_id: "revision-a",
      latest_revision: {
        revision_id: "revision-a",
        tenant_id: "tenant-a",
        session_id: "session-a",
        artifact_id: `artifact-${name}`,
        parent_revision_id: null,
        revision_number: 1,
        content: html,
        content_hash: "a".repeat(64),
        metadata: { path: `outputs/${name}`, content_mode: "output_html_v1" },
        created_by_actor: "system",
        created_from_changeset_id: null,
        created_at: "2026-11-03T09:00:00Z",
      },
      created_by_actor: "system",
      created_at: "2026-11-03T09:00:00Z",
      updated_at: "2026-11-03T09:00:00Z",
    })
    render(<FileViewerPane artifact={template} requestedTitle={name} loading={false} error={null} editable onSave={vi.fn()} onClose={vi.fn()} />)
    const shadow = screen.getByTestId("output-page").shadowRoot!
    const wrapper = shadow.querySelector("[data-output-root]")!
    expect(wrapper.getAttribute("data-profile")).toBe(name.replace(".html", ""))
    expect(wrapper.querySelector(name === "deck.html" ? "main[data-deck] > section[data-slide]" : "main[data-doc]")).not.toBeNull()
    expect(screen.queryByText("This file can’t be shown, reload the workspace.")).toBeNull()
  })
})
