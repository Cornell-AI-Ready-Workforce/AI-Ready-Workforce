/**
 * A file has one title row and no second bar. A source shows its read-only
 * label and its Source or Notes switch there (L585); an output shows its save
 * status with the revision, or the read-only label when it cannot be edited,
 * and History (L787). L586: an empty output field
 * shows no mark but keeps one line.
 */

import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { deckArtifact } from "@/__tests__/factories/deck-artifact"
import { outputTemplateArtifact, served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

afterEach(cleanup)

function textArtifact(title: string, content: string, status: string): CandidateWorkspaceArtifact {
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: title.split(".").at(-1) ?? "text",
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
      content_hash: "sha256:test",
      metadata: { path: `sources/${title}`, content_mode: "full" },
      created_by_actor: "system",
      created_from_changeset_id: null,
      created_at: "2026-08-02T12:00:00Z",
    },
    created_by_actor: "system",
    created_at: "2026-08-02T12:00:00Z",
    updated_at: "2026-08-02T12:00:00Z",
  })
}

function open(artifact: CandidateWorkspaceArtifact, props: Partial<Parameters<typeof FileViewerPane>[0]> = {}) {
  return render(
    <FileViewerPane artifact={artifact} requestedTitle={artifact.title} loading={false} error={null} onClose={vi.fn()} {...props} />,
  )
}

const titleRow = () => screen.getByTestId("cowork-file-viewer").querySelector("header")!
const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

describe("the title row of a source (L585)", () => {
  it("shows the read-only label as the title-row badge and renders no second bar", () => {
    open(textArtifact("roster.txt", "Plain text", "source"))
    const label = screen.getByText("Read only")
    expect(titleRow().contains(label)).toBe(true)
    // The title shortens at a narrow panel; the badge keeps one line.
    expect(label).toHaveClass("shrink-0", "whitespace-nowrap")
    expect(screen.getAllByText("Read only")).toHaveLength(1)
    expect(titleRow().nextElementSibling).toHaveAttribute("data-file-view")
    expect(screen.queryByRole("button", { name: "History" })).toBeNull()
  })

  it("keeps the live label text in a submitted session", () => {
    open(textArtifact("roster.txt", "Plain text", "source"), { submitted: true })
    expect(titleRow().contains(screen.getByText("Submitted · read only"))).toBe(true)
  })

  it("puts a Markdown source's Source switch in the title row, left of the label, and it still works", () => {
    const onView = vi.fn()
    open(textArtifact("guide.md", "# Guide", "source"), { onView })
    const toggle = screen.getByRole("button", { name: "Source" })
    expect(titleRow().contains(toggle)).toBe(true)
    expect(before(toggle, screen.getByText("Read only"))).toBe(true)
    expect(screen.getByTestId("cowork-file-viewer")).not.toHaveTextContent(/revision/i)
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "true")
    expect(screen.queryByRole("heading", { name: "Guide" })).toBeNull()
    expect(screen.getByText("# Guide")).toBeInTheDocument()
    expect(onView).toHaveBeenLastCalledWith("artifact-guide.md", { view_mode: "source", revision_id: "revision-a" })

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "false")
    expect(screen.getByRole("heading", { name: "Guide" })).toBeInTheDocument()
    expect(screen.queryByText("# Guide")).toBeNull()
    expect(onView).toHaveBeenLastCalledWith("artifact-guide.md", { view_mode: "preview", revision_id: "revision-a" })
  })

  it("puts a deck source's Notes switch in the title row, left of the label, and it still works", () => {
    open({ ...deckArtifact(), status: "source" })
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const toggle = screen.getByRole("button", { name: "Notes" })
    expect(titleRow().contains(toggle)).toBe(true)
    expect(before(toggle, screen.getByText("Read only"))).toBe(true)

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("region", { name: "Notes" })).toHaveTextContent("Operations hiring ran two weeks behind plan")
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByRole("region", { name: "Notes" })).toBeNull()
  })
})

describe("the title row of an output (L787)", () => {
  const output = textArtifact("memo.txt", "Before", "active")
  const editable = { editable: true, onSave: vi.fn(), revisions: [output.latest_revision!] }

  it("shows the save status with the revision, then History, with no second bar and no Output label", () => {
    open(output, editable)
    const status = screen.getByText("Saved · revision 1")
    const history = screen.getByRole("button", { name: "History" })
    expect(titleRow().contains(status)).toBe(true)
    expect(titleRow().contains(history)).toBe(true)
    expect(before(status, history)).toBe(true)
    expect(screen.queryByText("Output")).toBeNull()
    expect(screen.queryByRole("tablist")).toBeNull()
    expect(titleRow().nextElementSibling).toHaveAttribute("data-file-view")
  })

  it.each([
    ["text file", output],
    ["deck", deckArtifact()],
    ["HTML output", outputTemplateArtifact("email.html")],
  ])("shows Read only, then History, for a %s when direct editing is off", (_kind, file) => {
    const { unmount } = open({ ...file, status: "active" }, { onSave: vi.fn() })
    expect(before(screen.getByText("Read only"), screen.getByRole("button", { name: "History" }))).toBe(true)
    expect(titleRow()).not.toHaveTextContent(/Saved/)
    unmount()

    open({ ...file, status: "active" }, { submitted: true })
    expect(titleRow().contains(screen.getByText("Submitted · read only"))).toBe(true)
  })

  it("opens History with one press and goes back to the kept draft with the next", () => {
    const onView = vi.fn()
    open(output, { ...editable, onView })
    fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), { target: { value: "My draft" } })
    const history = screen.getByRole("button", { name: "History" })
    expect(history).toHaveAttribute("aria-pressed", "false")

    fireEvent.click(history)
    expect(history).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("region", { name: "History" })).toHaveTextContent("Revision 1")
    expect(screen.queryByRole("textbox")).toBeNull()
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    fireEvent.click(history)
    expect(history).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByRole("region", { name: "History" })).toBeNull()
    expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("My draft")
    expect(onView).toHaveBeenLastCalledWith("artifact-memo.txt", { view_mode: "preview", revision_id: "revision-a" })
  })

  it.each(["preview", "history"] as const)("shows the editor and holds the History switch during the tour, for a file left on its %s view", (initialMode) => {
    open(textArtifact("memo.txt", "Before", "active"), { editable: true, onSave: vi.fn(), tourDemo: true, initialMode })
    expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "History" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "History" })).toHaveAttribute("aria-pressed", "false")
  })

  it("keeps History in a submitted session", () => {
    open(output, { submitted: true, revisions: [output.latest_revision!] })
    expect(titleRow().contains(screen.getByText("Submitted · read only"))).toBe(true)
    fireEvent.click(screen.getByRole("button", { name: "History" }))
    expect(screen.getByRole("region", { name: "History" })).toHaveTextContent("Revision 1")
  })

  it("keeps the label of a file with an unknown status", () => {
    open(textArtifact("odd.txt", "Text", "imported"))
    expect(titleRow().contains(screen.getByText("Unclassified"))).toBe(true)
  })
})

describe("an empty output field (L586)", () => {
  it.each(["email.html", "document.html", "deck.html"])("has no outline in %s and keeps one line", (name) => {
    const { container } = open(outputTemplateArtifact(name), { editable: true, onSave: vi.fn() })
    const shadows = [...container.querySelectorAll("*")].flatMap((element) => (element.shadowRoot ? [element.shadowRoot] : []))
    expect(shadows.length).toBeGreaterThan(0)
    for (const shadow of shadows) {
      const css = [...shadow.querySelectorAll("style")].map((style) => style.textContent).join("\n")
      const emptyRules = css.split(/(?<=\})/u).filter((rule) => rule.includes(":empty") && !rule.includes("display:none"))
      expect(emptyRules.map((rule) => rule.trim())).toEqual(['[data-id]:empty::after{content:"\\200b"}'])
      // L743: no box under the pointer or on the element in edit; the element a refused save names keeps its outline.
      expect(css).not.toMatch(/:hover\{outline/u)
      expect(css).toContain("[contenteditable]{outline:none!important;cursor:text}")
      // The keyboard outline is the focus ring: 2 px accent, 2 px offset (DESIGN.md).
      expect(css).toContain(":host([data-output-keyboard]) [contenteditable]{outline:2px solid var(--color-accent)!important;outline-offset:2px!important}")
      expect(css).toContain("[data-output-highlight]{outline:2px solid var(--color-accent)!important")
    }
  })

  it("keeps an empty email field's row and still takes typing", () => {
    open(outputTemplateArtifact("email.html"), { editable: true, onSave: vi.fn() })
    const cc = screen.getByTestId("output-page").shadowRoot!.querySelector('[data-field="cc"]') as HTMLElement
    expect(cc.textContent).toBe("")
    fireEvent.click(cc)
    expect(cc).toHaveAttribute("contenteditable")
    cc.textContent = "ops@example.com"
    fireEvent.input(cc)
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
  })
})
