/**
 * L585: a source shows its read-only label, and its Source or Notes switch, in
 * the title row and has no second bar; an output keeps both rows. L586: an
 * empty output field shows no mark but keeps one line.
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
// The "Output" badge as an output's title row renders it.
function outputBadgeClass(): string {
  const output = textArtifact("memo.txt", "Before", "active")
  const { unmount } = open(output, { editable: true, onSave: vi.fn() })
  const className = screen.getByText("Output").className
  unmount()
  return className
}
const before = (a: Element, b: Element) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING)

describe("the title row of a source (L585)", () => {
  it("shows the read-only label as the title-row badge and renders no second bar", () => {
    const outputBadge = outputBadgeClass()
    open(textArtifact("roster.txt", "Plain text", "source"))
    const label = screen.getByText("Source · read only")
    expect(titleRow().contains(label)).toBe(true)
    expect(label.className).toBe(outputBadge)
    // The title shortens at a narrow panel; the badge keeps one line.
    expect(label).toHaveClass("shrink-0", "whitespace-nowrap")
    expect(screen.getAllByText("Source · read only")).toHaveLength(1)
    // After the title row comes the tab root, whose first child is the content, not a bar.
    expect(titleRow().nextElementSibling!.firstElementChild).toHaveAttribute("role", "tabpanel")
    expect(screen.queryByRole("tablist")).toBeNull()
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
    expect(before(toggle, screen.getByText("Source · read only"))).toBe(true)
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
    expect(before(toggle, screen.getByText("Source · read only"))).toBe(true)

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "true")
    expect(screen.getByRole("region", { name: "Notes" })).toHaveTextContent("Operations hiring ran two weeks behind plan")
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute("aria-pressed", "false")
    expect(screen.queryByRole("region", { name: "Notes" })).toBeNull()
  })
})

describe("the rows of an output (L585)", () => {
  it("keeps the Output badge in the title row and the tabs and save status in the second bar", () => {
    const output = textArtifact("memo.txt", "Before", "active")
    open(output, { editable: true, onSave: vi.fn(), revisions: [output.latest_revision!] })
    expect(titleRow().textContent).toContain("Output")
    expect(titleRow().querySelector("button[aria-pressed]")).toBeNull()
    const status = screen.getByText("Saved · revision 1")
    expect(titleRow().contains(status)).toBe(false)
    expect(status.closest("div")!.parentElement!.contains(screen.getByRole("tablist"))).toBe(true)
    expect(screen.getByRole("tab", { name: "Work" })).toBeInTheDocument()
    expect(screen.getByRole("tab", { name: "History" })).toBeInTheDocument()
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
