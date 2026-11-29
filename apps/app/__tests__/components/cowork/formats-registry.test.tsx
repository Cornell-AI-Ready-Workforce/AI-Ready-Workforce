import { createHash } from "node:crypto"
import { readFileSync } from "node:fs"
import { join } from "node:path"

import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { FORMAT_SPECS } from "@/components/candidate/cowork/formats/format-spec"
import { formatViews } from "@/components/candidate/cowork/formats/registry"
import { MAIL_CSS } from "@/components/candidate/cowork/profiles/email"
import { selectWorkspaceArtifactRenderer } from "@/components/candidate/cowork/workspace-artifact-renderer"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"
import type { WorkspaceFormat } from "@/lib/aiw/workspace-artifact-types"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function artifact(title: string, content: string, contentMode: string | null, status = "active"): CandidateWorkspaceArtifact {
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "html",
    title,
    status,
    latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: `artifact-${title}`,
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "a".repeat(64),
      metadata: { path: `outputs/${title}`, ...(contentMode ? { content_mode: contentMode } : {}) },
      created_by_actor: "assistant",
      created_from_changeset_id: null,
      created_at: "2026-11-02T10:31:00Z",
    },
    created_by_actor: "assistant",
    created_at: "2026-11-02T10:31:00Z",
    updated_at: "2026-11-02T10:31:00Z",
  })
}

const EMAIL = `<!DOCTYPE html>
<html lang="en" data-doc-version="1" data-profile="email"><head><meta charset="utf-8"><title>Re: Q3 West</title><style>body{color:var(--doc-fg)}</style></head>
<body><main data-doc><header data-email><p data-field="from" data-id="from">Alex</p><p data-field="to" data-id="to">Dana</p><p data-field="cc" data-id="cc"></p><p data-field="bcc" data-id="bcc"></p><p data-field="subject" data-id="subject">Re: Q3 West</p></header>
<section data-body><p data-id="b1">Hi Dana,</p><ul><li data-id="b2">First</li><li data-id="b3">Second</li></ul></section></main></body></html>`

function pane(file: CandidateWorkspaceArtifact, props: Partial<Parameters<typeof FileViewerPane>[0]> = {}) {
  return render(
    <FileViewerPane artifact={file} requestedTitle={file.title} loading={false} error={null} editable onClose={vi.fn()} {...props} />,
  )
}

function page(): ShadowRoot {
  return screen.getByTestId("output-page").shadowRoot!
}

describe("the format registry", () => {
  it("gives every server format a draft adapter choice, an anchor, a Work view and a History body", () => {
    for (const format of Object.keys(FORMAT_SPECS) as WorkspaceFormat[]) {
      const views = formatViews(format)
      expect(views.Work, format).toBeTypeOf("function")
      expect(views.History, format).toBeTypeOf("function")
      expect(selectWorkspaceArtifactRenderer({ ...artifact("x.html", "x", null), format }).kind, format).toBeTypeOf("string")
    }
  })

  it("reads whether the candidate can save from the payload, not from the file's status or extension", () => {
    const notes = artifact("notes.txt", "Hello", null)
    const view = pane({ ...notes, read_only: true }, { onSave: vi.fn() })
    expect(screen.getByRole("tab", { name: "Preview" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /^Save/ })).not.toBeInTheDocument()
    view.unmount()
    pane(notes, { onSave: vi.fn() })
    expect(screen.getByRole("tab", { name: "Work" })).toBeInTheDocument()
  })

  // The backend accepts a document_v1 marker on a body without schema_version
  // (the document_no_schema golden); it displays as its text, as before the registry.
  it("shows a marker-only document as text and keeps the error for a malformed declared one", () => {
    const golden = JSON.parse(readFileSync(join(process.cwd(), "../api/tests/fixtures/format_characterization/inputs/document_no_schema.json"), "utf8"))
    const markerOnly = served({
      ...artifact(golden.title, "", null),
      artifact_type: golden.artifact_type,
      latest_revision: { ...artifact(golden.title, "", null).latest_revision!, content: golden.content, metadata: golden.metadata },
    })
    expect(markerOnly.format).toBe("document_v1")
    expect(selectWorkspaceArtifactRenderer(markerOnly)).toEqual({ kind: "markdown" })
    const view = pane(markerOnly)
    expect(screen.getByText(/SwiftSeal Recovery Working Session Plan/)).toBeInTheDocument()
    expect(screen.queryByRole("alert")).not.toBeInTheDocument()
    view.unmount()
    const malformed = served({
      ...markerOnly,
      latest_revision: { ...markerOnly.latest_revision!, content: { ...golden.content, schema_version: "document_v1", blocks: [{ block_id: 1 }] } },
    })
    expect(selectWorkspaceArtifactRenderer(malformed)).toEqual({ kind: "invalid_semantic_document" })
    pane(malformed)
    expect(screen.getByRole("alert")).toHaveTextContent("This structured file couldn't be displayed.")
  })

  it("edits a workbook output whose body is a string and whose title has no extension", () => {
    const base = artifact("Rooms plan", "Room A: 10 seats", null)
    const rooms = served({
      ...base,
      artifact_type: "xlsx",
      latest_revision: { ...base.latest_revision!, metadata: {} },
    })
    expect([rooms.format, rooms.read_only]).toEqual(["workbook", false])
    const onSave = vi.fn(() => new Promise<never>(() => {}))
    pane(rooms, { onSave })
    expect(screen.getByRole("tab", { name: "Work" })).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Edit" }))
    fireEvent.change(screen.getByRole("textbox", { name: "Work for Rooms plan" }), { target: { value: "Room A: 12 seats" } })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ content: "Room A: 12 seats" }))
  })
})

const SOURCE = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Q3 dashboard</title>
</head>
<body><p>West closed Q3 at $1.42M.</p></body>
</html>`

describe("an output_html_v1 email", () => {
  it("draws the mail look and the date outside the stored file, with the theme tokens on the host", () => {
    pane(artifact("reply.html", EMAIL, "output_html_v1"))
    const root = page()
    const drawn = Array.from(root.querySelectorAll("header[data-email] > [data-aiw-render]"), (node) => [node.getAttribute("data-aiw-render"), node.getAttribute("data-aiw-text"), node.textContent])
    // L589: no field labels but the recipient ones, drawn as CSS generated content; the date stays the save time.
    expect(drawn.slice(0, 4)).toEqual([["avatar", "A", ""], ["label-to", null, ""], ["label-cc", null, ""], ["label-bcc", null, ""]])
    expect(drawn[4]).toEqual(["date", expect.stringMatching(/\d/), ""])
    expect(root.querySelector("header[data-email]")!.lastElementChild!.getAttribute("data-field")).toBe("subject")
    expect(root.querySelector("style")!.textContent).toMatch(/^:host\{all:initial;color-scheme:(light|dark);--doc-bg:#/)
    expect(Array.from(root.querySelectorAll("style"), (style) => style.textContent).join("")).toContain("svg{overflow:hidden!important}")
    expect(Array.from(root.querySelectorAll("style"), (style) => style.textContent).join("")).toContain(MAIL_CSS)
  })

  it("draws the avatar again after the From value is typed", () => {
    pane(artifact("reply.html", EMAIL, "output_html_v1"), { onSave: vi.fn() })
    const from = page().querySelector('[data-id="from"]') as HTMLElement
    fireEvent.click(from)
    ;(from.firstChild as Text).data = "Jordan Ellis <jordan@example.test>"
    fireEvent.input(from)
    expect(page().querySelector('[data-aiw-render="avatar"]')!.getAttribute("data-aiw-text")).toBe("JE")
  })

  it("saves typed text and an added item as output_transaction_v1 ops", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("offline"))
    pane(artifact("reply.html", EMAIL, "output_html_v1"), { onSave })
    const greeting = page().querySelector('[data-id="b1"]') as HTMLElement
    fireEvent.click(greeting)
    expect(greeting.getAttribute("contenteditable")).toBe("true")
    ;(greeting.firstChild as Text).data = "Hi Dana and team,"
    fireEvent.input(greeting)
    const second = page().querySelector('[data-id="b3"]') as HTMLElement
    fireEvent.click(second)
    fireEvent.keyDown(second, { key: "Enter" })
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    expect(onSave.mock.calls[0][0]).toMatchObject({
      base_revision_id: "revision-a",
      ops: [
        { kind: "set_text", id: "b1", expected_text: "Hi Dana,", html: "Hi Dana and team," },
        { kind: "insert_sibling", after_id: "b3", id: "n1", html: "" },
      ],
    })
  })
})

describe("a source_html_v1 source", () => {
  it("opens read-only in its sandboxed frame, and Add to chat sends the quote and its hash", async () => {
    const onAddContext = vi.fn().mockResolvedValue(undefined)
    const source = artifact("dashboard.html", SOURCE, "source_html_v1", "source")
    expect([source.format, source.format_editable, source.read_only]).toEqual(["source_html_v1", false, true])
    pane(source, { onAddContext })
    const frame = screen.getByTitle("dashboard.html") as HTMLIFrameElement
    expect(frame.getAttribute("sandbox")).toBe("allow-scripts")
    expect(screen.queryByRole("button", { name: /^Save/ })).not.toBeInTheDocument()

    const postMessage = vi.spyOn(frame.contentWindow!, "postMessage").mockImplementation(() => {})
    await act(() => new Promise<void>((resolve) => setImmediate(resolve)))
    vi.spyOn(frame, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ x: 100, y: 100, width: 600, height: 400 }))
    Object.defineProperties(frame, { clientWidth: { value: 600 }, clientHeight: { value: 400 } })
    const send = (data: unknown) =>
      act(() => {
        window.dispatchEvent(new MessageEvent("message", { data, origin: "null", source: frame.contentWindow }))
      })
    fireEvent.load(frame)
    const nonce = (postMessage.mock.calls.map(([message]) => message as { type: string; nonce: string }).filter((message) => message.type === "aiw:hello").at(-1))!.nonce
    send({ type: "aiw:ready", nonce })
    const box = { x: 20, y: 130, width: 200, height: 20 }
    send({ type: "aiw:selection", nonce, quote: "West  closed\nQ3", rect: box, first_line: box, last_line: box })

    fireEvent.click(await screen.findByRole("button", { name: "Add to chat" }))
    await vi.waitFor(() => expect(onAddContext).toHaveBeenCalledTimes(1))
    expect(onAddContext.mock.calls[0][0]).toMatchObject({
      source_kind: "artifact_revision",
      source_id: source.artifact_id,
      source_revision_id: "revision-a",
      source_content_hash: "a".repeat(64),
      segments: [{ quote: "West closed Q3", quote_sha256: createHash("sha256").update("West closed Q3").digest("hex") }],
    })
  })
})
