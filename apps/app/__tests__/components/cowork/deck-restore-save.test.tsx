/**
 * A deck's Save during a History restore (split from deck-editor.test.tsx at
 * its size limit).
 */

import { readFileSync } from "node:fs"

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { deckArtifact, deckAt, deckRevision } from "@/__tests__/factories/deck-artifact"
import { appPath } from "@/__tests__/test-paths"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// The same edit as editBackfills in deck-editor.test.tsx, kept here on purpose:
// that file sits at its size baseline. jsdom cannot type into contenteditable,
// so the browser's change is made on the text node and announced with an input event.
function editBackfills() {
  const bullet = screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
  fireEvent.click(bullet)
  ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
  fireEvent.input(bullet)
}

describe("deck save during a History restore", () => {
  it("lets Ctrl or Cmd+S save only after the restore settles", async () => {
    let failRestore: (error: Error) => void = () => {}
    const onRestore = vi.fn(() => new Promise<never>((_, reject) => {
      failRestore = reject
    }))
    const onSave = vi.fn().mockRejectedValue(new Error("offline"))
    const first = deckArtifact().latest_revision!
    const latest = deckRevision("revision-b", 2, SAMPLE.replace("Voluntary turnover", "Voluntary attrition"))
    render(
      <FileViewerPane
        artifact={deckAt(latest)}
        revisions={[first, latest]}
        requestedTitle="q3-workforce-plan.html"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onRestore={onRestore}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    editBackfills()
    fireEvent.click(screen.getByRole("button", { name: "History" }))
    fireEvent.click(within(screen.getByText("Revision 1").closest("li")!).getByRole("button", { name: "Restore this version" }))
    fireEvent.click(await screen.findByRole("button", { name: "Restore and discard my draft" }))
    await vi.waitFor(() => expect(onRestore).toHaveBeenCalledTimes(1))
    const pane = screen.getByTestId("cowork-file-viewer")

    fireEvent.keyDown(pane, { key: "s", ctrlKey: true })
    fireEvent.keyDown(pane, { key: "s", metaKey: true })
    expect(onSave).not.toHaveBeenCalled()

    await act(async () => failRestore(new Error("offline")))
    fireEvent.keyDown(pane, { key: "s", ctrlKey: true })

    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
  })
})
