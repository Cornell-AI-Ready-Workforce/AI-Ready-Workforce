import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { deckArtifact } from "@/__tests__/factories/deck-artifact"
import { discardDraft } from "@/__tests__/discard-draft"
import { served, servedRevision } from "@/__tests__/factories/server-format"
import { FileViewerPane, type FileViewerPaneHandle } from "@/components/candidate/cowork/file-viewer-pane"
import { focusOutputBodyEnd } from "@/components/candidate/cowork/output-body"
import { grownSlides } from "@/components/candidate/cowork/formats/output/output-view-state"
import { formatViews } from "@/components/candidate/cowork/formats/registry"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function revision(content: string, number: number) {
  return {
    revision_id: `revision-${number}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_id: "artifact-out",
    parent_revision_id: null,
    revision_number: number,
    content,
    content_hash: `${number}`.repeat(64),
    metadata: { path: "outputs/out.html", content_mode: "output_html_v1" },
    created_by_actor: "assistant",
    created_from_changeset_id: null,
    created_at: "2026-11-02T10:31:00Z",
  }
}

function artifact(content: string, number = 1): CandidateWorkspaceArtifact {
  return served({
    artifact_id: "artifact-out",
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "html",
    title: "out.html",
    status: "active",
    latest_revision_id: `revision-${number}`,
    latest_revision: revision(content, number),
    created_by_actor: "assistant",
    created_at: "2026-11-02T10:31:00Z",
    updated_at: "2026-11-02T10:31:00Z",
  })
}

function file(profile: string, main: string): string {
  // A deck's stylesheet must keep the 16:9 slide (output-html-v1.md § Profiles).
  const style = profile === "deck" ? "p{margin:0}section[data-slide]{aspect-ratio:16/9}" : "p{margin:0}"
  return `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="${profile}"><head><meta charset="utf-8"><title>Out</title><style>${style}</style></head><body>${main}</body></html>`
}

const DOCUMENT = file("document", '<main data-doc><p data-id="p1">Intro</p><ul><li data-id="b1">First</li><li data-id="b2">Second</li></ul></main>')
const EMAIL = file("email", '<main data-doc><header data-email><p data-field="from" data-id="from">You</p><p data-field="to" data-id="to">Dana</p><p data-field="cc" data-id="cc"></p><p data-field="bcc" data-id="bcc"></p><p data-field="subject" data-id="subject">Plan</p></header><section data-body><p data-id="e1">Hi Dana,</p><p data-id="e2">Here is the plan.</p></section></main>')

function page(): ShadowRoot {
  return screen.getByTestId("output-page").shadowRoot!
}

function pane(output: CandidateWorkspaceArtifact, onSave = vi.fn()) {
  return render(
    <FileViewerPane artifact={output} requestedTitle="out.html" loading={false} error={null} editable onSave={onSave} onReadLatestArtifact={vi.fn()} onClose={vi.fn()} />,
  )
}

describe("the output editor's Return to editor", () => {
  it("keeps an edit with no place in the newer file in view, and dirty, until Cancel discards it", async () => {
    const latest = servedRevision(revision(DOCUMENT.replace('<li data-id="b2">Second</li>', ""), 2))
    const onSave = vi.fn().mockRejectedValue(new CandidateApiError("Stale", 409, "stale_base_revision", latest))
    pane(artifact(DOCUMENT), onSave)
    const second = page().querySelector('[data-id="b2"]') as HTMLElement
    fireEvent.click(second)
    ;(second.firstChild as Text).data = "Second, edited"
    fireEvent.input(second)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    fireEvent.click(await screen.findByRole("button", { name: "Return to editor" }))

    const report = screen.getByRole("alert")
    expect(report).toHaveTextContent("Second, edited")
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")

    discardDraft()
    expect(screen.queryByText("Second, edited")).not.toBeInTheDocument()
    expect(screen.getByText("Saved · revision 2")).toBeInTheDocument()
  })
})

describe("the tour's edit step", () => {
  it("saves nothing from an output's demonstration draft and throws it away when the step ends", () => {
    const onSave = vi.fn()
    const ref: { current: FileViewerPaneHandle | null } = { current: null }
    render(
      <FileViewerPane ref={ref} artifact={artifact(DOCUMENT)} requestedTitle="out.html" loading={false} error={null} editable tourDemo onSave={onSave} onClose={vi.fn()} />,
    )
    const intro = page().querySelector('[data-id="p1"]') as HTMLElement
    fireEvent.click(intro)
    ;(intro.firstChild as Text).data = "Intro, typed on the tour"
    fireEvent.input(intro)
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    // Save, Cmd+S and Send (which saves a dirty output first).
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")
    fireEvent.keyDown(intro, { key: "s", metaKey: true })
    expect(ref.current!.saveHostDraft()).toBeNull()
    expect(onSave).not.toHaveBeenCalled()

    act(() => ref.current!.discardTourDraft())
    expect(page().querySelector('[data-id="p1"]')!.textContent).toBe("Intro")
    expect(screen.getByText("Saved · revision 1")).toBeInTheDocument()
    expect(onSave).not.toHaveBeenCalled()
  })

  it.each([
    ["a document's last text element in main", DOCUMENT, "b2"],
    ["an email's last element in its body", EMAIL, "e2"],
  ])("puts the caret at the end of %s, so typing edits it", (_, content, id) => {
    const { container } = render(
      <FileViewerPane artifact={artifact(content)} requestedTitle="out.html" loading={false} error={null} editable tourDemo onSave={vi.fn()} onClose={vi.fn()} />,
    )
    act(() => focusOutputBodyEnd(container))

    const last = page().querySelector(`[data-id="${id}"]`) as HTMLElement
    expect(last).toHaveAttribute("contenteditable", "true")
    expect(page().querySelectorAll('[contenteditable="true"]')).toHaveLength(1)
    expect(page().host).not.toHaveAttribute("data-output-keyboard")
    ;(last.firstChild as Text).data += " Typed on the tour."
    fireEvent.input(last)
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
  })

  it("leaves Escape in the page to the tour: the typing stays until the tour drops it", () => {
    const onClose = vi.fn()
    render(
      <FileViewerPane artifact={artifact(DOCUMENT)} requestedTitle="out.html" loading={false} error={null} editable tourDemo onSave={vi.fn()} onClose={onClose} />,
    )
    const intro = page().querySelector('[data-id="p1"]') as HTMLElement
    fireEvent.click(intro)
    ;(intro.firstChild as Text).data = "Intro, typed on the tour"
    fireEvent.input(intro)

    // Not prevented: the event goes on to the tour's Escape.
    expect(fireEvent.keyDown(intro, { key: "Escape" })).toBe(true)
    expect(intro.textContent).toBe("Intro, typed on the tour")
    expect(onClose).not.toHaveBeenCalled()
  })

  it("restores the element on Escape outside the tour, and keeps the file open", () => {
    const onClose = vi.fn()
    render(
      <FileViewerPane artifact={artifact(DOCUMENT)} requestedTitle="out.html" loading={false} error={null} editable onSave={vi.fn()} onClose={onClose} />,
    )
    const intro = page().querySelector('[data-id="p1"]') as HTMLElement
    fireEvent.click(intro)
    ;(intro.firstChild as Text).data = "Intro, edited"
    fireEvent.input(intro)

    expect(fireEvent.keyDown(intro, { key: "Escape" })).toBe(false)
    expect(page().querySelector('[data-id="p1"]')!.textContent).toBe("Intro")
    expect(onClose).not.toHaveBeenCalled()
  })

  it("saves nothing from a deck_html_v1 deck's demonstration draft either", () => {
    const onSave = vi.fn()
    const ref: { current: FileViewerPaneHandle | null } = { current: null }
    render(
      <FileViewerPane ref={ref} artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable tourDemo onSave={onSave} onClose={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const bullet = () => screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
    const saved = bullet().textContent
    fireEvent.click(bullet())
    ;(bullet().lastChild as Text).data = " typed on the tour"
    fireEvent.input(bullet())
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()

    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")
    fireEvent.keyDown(bullet(), { key: "s", metaKey: true })
    expect(ref.current!.saveHostDraft()).toBeNull()
    act(() => ref.current!.discardTourDraft())
    expect(bullet().textContent).toBe(saved)
    expect(onSave).not.toHaveBeenCalled()
  })
})

describe("an output's History", () => {
  // Each count parses both files, and each poll renders the open History again.
  it("counts a revision's changed lines only while its details are open", () => {
    const lineText = vi.spyOn(formatViews("output_html_v1"), "lineText")
    const shorter = DOCUMENT.replace('<li data-id="b2">Second</li>', "")
    const history = (error: string | null) => (
      <FileViewerPane artifact={artifact(DOCUMENT, 2)} revisions={[servedRevision(revision(shorter, 1)), servedRevision(revision(DOCUMENT, 2))]} initialMode="history" requestedTitle="out.html" loading={false} error={error} onClose={vi.fn()} />
    )
    const { rerender } = render(history(null))
    rerender(history("Refresh failed"))
    expect(lineText).not.toHaveBeenCalled()

    fireEvent.click(screen.getAllByText("Revision details")[0])
    expect(screen.getByText("+1 / −0 lines")).toBeInTheDocument()
  })
})

describe("the output editor's Undo and Redo", () => {
  it("undo Enter with Cmd+Z, back to the saved file, and redo it with Cmd+Shift+Z", () => {
    pane(artifact(DOCUMENT))
    const intro = page().querySelector('[data-id="p1"]')!
    fireEvent.click(intro)
    fireEvent.keyDown(intro, { key: "Enter" })
    expect(page().querySelector('[data-id="n1"]')).not.toBeNull()
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    fireEvent.keyDown(page().querySelector('[data-id="n1"]')!, { key: "z", metaKey: true })
    expect(page().querySelector('[data-id="n1"]')).toBeNull()
    expect(screen.getByText("Saved · revision 1")).toBeInTheDocument()
    fireEvent.keyDown(page().querySelector('[data-id="p1"]')!, { key: "z", metaKey: true, shiftKey: true })
    expect(page().querySelector('[data-id="n1"]')).not.toBeNull()
  })

  it("keep their steps after Return to editor when the draft is typed back to the saved file", async () => {
    const latest = servedRevision(revision(DOCUMENT.replace(">First<", ">First, by the Assistant<"), 2))
    const onSave = vi.fn().mockRejectedValue(new CandidateApiError("Stale", 409, "stale_base_revision", latest))
    pane(artifact(DOCUMENT), onSave)
    const type = (text: string) => {
      const intro = page().querySelector('[data-id="p1"]') as HTMLElement
      fireEvent.click(intro)
      fireEvent(intro, new InputEvent("beforeinput", { bubbles: true, composed: true, inputType: "insertText" }))
      ;(intro.firstChild as Text).data = text
      fireEvent.input(intro)
    }
    type("Intro, edited")
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    fireEvent.click(await screen.findByRole("button", { name: "Return to editor" }))
    expect(page().querySelector('[data-id="b1"]')!.textContent).toBe("First, by the Assistant")
    type("Intro")
    expect(screen.getByText("Saved · revision 2")).toBeInTheDocument()

    fireEvent.keyDown(page().querySelector('[data-id="p1"]')!, { key: "z", metaKey: true })
    expect(page().querySelector('[data-id="p1"]')!.textContent).toBe("Intro, edited")
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    fireEvent.keyDown(page().querySelector('[data-id="p1"]')!, { key: "z", metaKey: true, shiftKey: true })
    expect(page().querySelector('[data-id="p1"]')!.textContent).toBe("Intro")
    expect(screen.getByText("Saved · revision 2")).toBeInTheDocument()
  })
})

describe("the slide overflow warning (H16)", () => {
  it("names the slides whose overflow grew, and only those", () => {
    const number = (id: string) => Number(id.slice(1))
    expect(grownSlides(null, { s1: 90 }, number)).toEqual([])
    expect(grownSlides({ s1: 0, s2: 40 }, { s1: 0.5, s2: 80, s3: 12 }, number)).toEqual([2, 3])
  })

  it("warns after a newer revision makes a slide run past its frame", () => {
    // jsdom has no layout: a slide holding LONG runs 160 px past its 540 px box.
    vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(540)
    vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function scrollHeight(this: HTMLElement) {
      return this.matches("section[data-slide]") && this.textContent?.includes("LONG") ? 700 : 540
    })
    const deck = (second: string) => file("deck", `<main data-deck><section data-slide="1" data-id="s1" data-layout="title"><h1 data-id="t">Title</h1></section><section data-slide="2" data-id="s2" data-layout="bullets"><h2 data-id="h">${second}</h2></section></main>`)
    const view = pane(artifact(deck("Short"), 1))
    expect(screen.queryByRole("status", { name: "" })).toBeNull()
    act(() => {
      view.rerender(
        <FileViewerPane artifact={artifact(deck("LONG text"), 2)} requestedTitle="out.html" loading={false} error={null} editable onSave={vi.fn()} onClose={vi.fn()} />,
      )
    })
    expect(screen.getByText("Text runs past the bottom of slide 2. Shorten it so it fits.")).toBeInTheDocument()
  })
})
