import { createHash } from "node:crypto"
import { readFileSync } from "node:fs"

import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { deckArtifact, deckAt, deckRevision } from "@/__tests__/factories/deck-artifact"
import { discardDraft } from "@/__tests__/discard-draft"
import type { AddWorkspaceContext } from "@/components/candidate/cowork/context-selection"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import { appPath } from "@/__tests__/test-paths"

type FileViewerPaneProps = Parameters<typeof FileViewerPane>[0]

const SAMPLE = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")

function renderEditor(slide = 3) {
  const onSave = vi.fn().mockRejectedValue(new Error("not expected"))
  render(
    <FileViewerPane
      artifact={deckArtifact()}
      requestedTitle="q3-workforce-plan.html"
      loading={false}
      error={null}
      editable
      onSave={onSave}
      onAddContext={vi.fn()}
      onClose={vi.fn()}
    />,
  )
  fireEvent.click(screen.getByRole("button", { name: `Slide ${slide}` }))
  return onSave
}

function canvas(): ShadowRoot {
  return screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!
}

function element(id: string): HTMLElement {
  return canvas().querySelector(`[data-id="${id}"]`) as HTMLElement
}

// jsdom cannot type into contenteditable; the browser's change is made on the
// text node and announced with an input event, as typing does.
function type(target: HTMLElement, node: Node, data: string) {
  ;(node as Text).data = data
  fireEvent.input(target)
}

async function saveOps(onSave: ReturnType<typeof vi.fn>) {
  fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
  await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
  return onSave.mock.calls[0][0]
}

const ELEMENT_BOX = Element.prototype.getBoundingClientRect

// jsdom keeps no selection inside a shadow root and has no layout: the
// browser's composed range, the pane, the shown slide's box and the selected
// text's box stand in. The slide fills the pane.
function select(start: [Node, number], end: [Node, number]) {
  const range = new StaticRange({ startContainer: start[0], startOffset: start[1], endContainer: end[0], endOffset: end[1] })
  const selection = {
    rangeCount: 1,
    getComposedRanges: () => [range],
    getRangeAt: () => null,
    removeAllRanges: () => {},
  } as unknown as Selection
  vi.spyOn(document, "getSelection").mockReturnValue(selection)
  vi.spyOn(window, "getSelection").mockReturnValue(selection)
  const pane = { left: 0, right: 1000, top: 0, bottom: 700, width: 1000, height: 700, x: 0, y: 0 } as DOMRect
  const panel = document.querySelector("[data-deck-preview]")!.closest('[role="tabpanel"]')!
  vi.spyOn(panel, "getBoundingClientRect").mockReturnValue(pane)
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function slideBox(this: Element) {
    return this.matches("section[data-slide]") ? pane : ELEMENT_BOX.call(this)
  })
  Range.prototype.getClientRects = () =>
    [{ left: 100, right: 200, top: 280, bottom: 300, width: 100, height: 20, x: 100, y: 280 }] as unknown as DOMRectList
  act(() => {
    document.dispatchEvent(new Event("selectionchange"))
  })
}

function fontTrigger(label: string): HTMLElement {
  return within(screen.getByRole("toolbar", { name: "Selection" })).getByRole("combobox", { name: label })
}

// A font list opens from its trigger in the bubble; it renders in a portal,
// where a closed list can stay mounted, so the trigger names the open one.
function openFontList(label: string): HTMLElement {
  const trigger = fontTrigger(label)
  fireEvent.click(trigger)
  return document.getElementById(trigger.getAttribute("aria-controls")!)!
}

// A mouse choice: Base UI commits an item on a click that started on it.
function chooseFont(label: string, option: string) {
  const item = within(openFontList(label)).getByRole("option", { name: option })
  fireEvent.pointerDown(item, { pointerType: "mouse" })
  fireEvent.click(item)
}

// The list's option names; Escape closes it again.
function fontNames(label: string): string[] {
  const list = openFontList(label)
  const names = within(list).getAllByRole("option").map((option) => option.textContent ?? "")
  fireEvent.keyDown(list, { key: "Escape" })
  return names
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  Reflect.deleteProperty(Range.prototype, "getClientRects")
})

describe("deck in-place editor", () => {
  it("makes the clicked text element editable, one at a time", () => {
    renderEditor()

    fireEvent.click(element("s3-b1"))
    expect(element("s3-b1")).toHaveAttribute("contenteditable", "true")
    fireEvent.click(element("s3-b2"))
    expect(element("s3-b2")).toHaveAttribute("contenteditable", "true")
    expect(element("s3-b1")).not.toHaveAttribute("contenteditable")
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
  })

  it("turns one edit into one set_text with the saved text as expected_text", async () => {
    const onSave = renderEditor()
    const bullet = element("s3-b2")
    fireEvent.click(bullet)
    type(bullet, bullet.lastChild!, " roles open longer than 90 days")

    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    expect(await saveOps(onSave)).toEqual({
      base_revision_id: "revision-a",
      client_save_id: expect.any(String),
      ops: [{
        kind: "set_text",
        id: "s3-b2",
        html: "Backfills: <strong>6</strong> roles open longer than 90 days",
        expected_text: "Backfills: 6 roles open longer than 60 days",
      }],
    })
  })

  it("keeps marks in place while typing beside them", async () => {
    const onSave = renderEditor()
    const bullet = element("s3-b1")
    fireEvent.click(bullet)
    type(bullet, bullet.lastChild!, " FTE since 1 July (58 hires, 37 exits)")

    expect(bullet.querySelector("strong")).toHaveTextContent("+21")
    const { ops } = await saveOps(onSave)
    expect(ops).toEqual([expect.objectContaining({
      kind: "set_text",
      id: "s3-b1",
      html: "Net change: <strong>+21</strong> FTE since 1 July (58 hires, 37 exits)",
    })])
  })

  it("inserts a sibling with a fresh id on Enter", async () => {
    const onSave = renderEditor()
    const bullet = element("s3-b4")
    fireEvent.click(bullet)
    fireEvent.keyDown(bullet, { key: "Enter" })

    const added = bullet.nextElementSibling as HTMLElement
    expect(added.localName).toBe("li")
    expect(added).toHaveAttribute("data-id", "s3-e1")
    expect(added).toHaveAttribute("contenteditable", "true")
    added.append("Agency staff: 40 from November")
    fireEvent.input(added)

    expect(await saveOps(onSave)).toEqual({
      base_revision_id: "revision-a",
      client_save_id: expect.any(String),
      ops: [{ kind: "insert_sibling", after_id: "s3-b4", new_id: "s3-e1", html: "Agency staff: 40 from November" }],
    })
  })

  it("deletes an empty item on Backspace, but never the last item of its list", async () => {
    const onSave = renderEditor()
    for (const id of ["s3-b1", "s3-b2", "s3-b3"]) {
      const bullet = element(id)
      fireEvent.click(bullet)
      bullet.replaceChildren()
      fireEvent.input(bullet)
      fireEvent.keyDown(bullet, { key: "Backspace" })
      expect(element(id)).toBeNull()
    }
    const last = element("s3-b4")
    fireEvent.click(last)
    last.replaceChildren()
    fireEvent.input(last)
    fireEvent.keyDown(last, { key: "Backspace" })

    expect(element("s3-b4")).not.toBeNull()
    const { ops } = await saveOps(onSave)
    expect(ops).toEqual([
      { kind: "set_text", id: "s3-b4", html: "", expected_text: "Contractors: 84 FTE, down 12 from Q2" },
      { kind: "delete_element", id: "s3-b1" },
      { kind: "delete_element", id: "s3-b2" },
      { kind: "delete_element", id: "s3-b3" },
    ])
  })

  it("restores the element from the last saved deck on Esc, and keeps the file open", () => {
    const onClose = vi.fn()
    render(
      <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable onSave={vi.fn()} onClose={onClose} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const bullet = element("s3-b2")
    fireEvent.click(bullet)
    type(bullet, bullet.firstChild!, "Open roles: ")
    expect(screen.getByRole("button", { name: /^Save/ })).toBeInTheDocument()

    fireEvent.keyDown(bullet, { key: "Escape" })

    expect(element("s3-b2")).toHaveTextContent("Backfills: 6 roles open longer than 60 days")
    expect(element("s3-b2")).not.toHaveAttribute("contenteditable")
    expect(screen.queryByRole("button", { name: /^Save/ })).toBeNull()
    expect(onClose).not.toHaveBeenCalled()
  })

  it("pastes plain text only", async () => {
    const onSave = renderEditor()
    const bullet = element("s3-b3")
    fireEvent.click(bullet)
    fireEvent.paste(bullet, {
      clipboardData: { getData: (type: string) => (type === "text/plain" ? " Plain\nline" : '<img src="x" onerror="alert(1)"><b>bold</b>') },
    })

    expect(bullet.querySelector("img, b")).toBeNull()
    const { ops } = await saveOps(onSave)
    expect(ops[0]).toMatchObject({
      kind: "set_text",
      id: "s3-b3",
      html: "Voluntary turnover: <strong>2.9%</strong> for the quarter, against a 3.0% target Plain<br>line",
    })
  })

  it("writes Family, Size and Weight as set_font with the deck's token names", async () => {
    const onSave = renderEditor(6)
    const plain = element("s6-b1").firstChild!
    select([plain, 0], [plain, 7])
    const bar = screen.getByRole("toolbar", { name: "Selection" })
    expect(within(bar).getByRole("button", { name: "Add to chat" })).toBeInTheDocument()

    chooseFont("Family", "Serif")
    chooseFont("Size", "28 px")
    expect(fontTrigger("Family")).toHaveTextContent("Serif")
    expect(fontNames("Weight")).toEqual(["Default", "Regular", "Bold"])
    expect(fontNames("Size")).toEqual(["Default", "16 px", "20 px", "28 px"])

    const bold = element("s6-b2").firstChild!
    select([bold, 0], [bold, 7])
    chooseFont("Weight", "Default")

    const { ops } = await saveOps(onSave)
    expect(ops).toEqual([
      { kind: "set_font", id: "s6-b1", family: "--deck-font-serif", size: "--deck-size-lg" },
      { kind: "set_font", id: "s6-b2", weight: null },
    ])
  })

  it("chooses a font from the keyboard; Escape closes only the list, and the bubble outlives the selection", async () => {
    const onSave = vi.fn().mockRejectedValue(new Error("not expected"))
    const onClose = vi.fn()
    render(
      <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable onSave={onSave} onAddContext={vi.fn()} onClose={onClose} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 6" }))
    const plain = element("s6-b1").firstChild!
    select([plain, 0], [plain, 7])
    const family = fontTrigger("Family")
    act(() => family.focus())
    // The text selection goes once the bubble has focus; the bubble stays, and
    // its list (in a portal outside it) keeps it while focus is in the list.
    vi.spyOn(document, "getSelection").mockReturnValue(null)
    vi.spyOn(window, "getSelection").mockReturnValue(null)
    act(() => {
      document.dispatchEvent(new Event("selectionchange"))
    })

    fireEvent.keyDown(family, { key: "ArrowDown" })
    await vi.waitFor(() => expect(document.activeElement).toHaveTextContent("Default"))
    fireEvent.keyDown(document.activeElement!, { key: "Escape" })
    await vi.waitFor(() => expect(family).toHaveAttribute("aria-expanded", "false"))
    expect(onClose).not.toHaveBeenCalled()

    fireEvent.keyDown(family, { key: "ArrowDown" })
    await vi.waitFor(() => expect(document.activeElement).toHaveAttribute("role", "option"))
    for (const name of ["Sans", "Serif"]) {
      fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" })
      await vi.waitFor(() => expect(document.activeElement).toHaveTextContent(name))
    }
    fireEvent.keyDown(document.activeElement!, { key: "Enter" })

    await vi.waitFor(() => expect(fontTrigger("Family")).toHaveTextContent("Serif"))
    const { ops } = await saveOps(onSave)
    expect(ops).toEqual([{ kind: "set_font", id: "s6-b1", family: "--deck-font-serif" }])
  })

  it("wraps the selected text in strong for Bold", async () => {
    const onSave = renderEditor()
    const tail = element("s3-b2").lastChild!
    select([tail, 1], [tail, 6])

    fireEvent.click(screen.getByRole("button", { name: "Bold" }))

    const { ops } = await saveOps(onSave)
    expect(ops).toEqual([expect.objectContaining({
      kind: "set_text",
      id: "s3-b2",
      html: "Backfills: <strong>6</strong> <strong>roles</strong> open longer than 60 days",
    })])
  })

  it("checks the edited deck with the sanitizer's rules before sending any op", async () => {
    const onSave = renderEditor()
    const bullet = element("s3-b2")
    fireEvent.click(bullet)
    type(bullet, bullet.lastChild!, " roles open longer than 90 days")
    // Markup the editor never writes, as a browser extension might.
    element("s3-b1").setAttribute("onclick", "alert(1)")

    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    expect(await screen.findByRole("alert")).toHaveTextContent("This change adds a script trigger, which the deck doesn’t allow.")
    expect(onSave).not.toHaveBeenCalled()
  })

  // Add to chat on the edited Backfills bullet: "roles" in its text after the bold 6.
  function addEditedToChat(onSave: FileViewerPaneProps["onSave"], onAddContext: AddWorkspaceContext) {
    render(
      <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable onSave={onSave} onAddContext={onAddContext} onClose={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    editBackfills()
    return () => {
      const edited = element("s3-b2").lastChild!
      select([edited, 1], [edited, 6])
      fireEvent.click(within(screen.getByRole("toolbar", { name: "Selection" })).getByRole("button", { name: "Add to chat" }))
    }
  }

  it("saves an edited element before Add to chat, and the item names the new revision", async () => {
    const onSave = vi.fn().mockResolvedValue({ artifact: deckAt(deckRevision("revision-b", 2, SAMPLE.replace("60 days", "90 days"))) })
    const onAddContext = vi.fn<AddWorkspaceContext>(async () => undefined)
    addEditedToChat(onSave, onAddContext)()

    await vi.waitFor(() => expect(onAddContext).toHaveBeenCalledTimes(1))
    expect(onSave).toHaveBeenCalledTimes(1)
    expect(onSave.mock.calls[0][0]).toMatchObject({ base_revision_id: "revision-a", ops: [{ ...OPEN_LONGER, expected_text: "Backfills: 6 roles open longer than 60 days" }] })
    expect(onSave.mock.invocationCallOrder[0]).toBeLessThan(onAddContext.mock.invocationCallOrder[0])
    expect(onAddContext.mock.calls[0][0]).toMatchObject({
      source_revision_id: "revision-b",
      source_content_hash: "b".repeat(64),
      segments: [{ text_node_id: "s3-b2", start_utf16: 13, end_utf16: 18, quote_sha256: createHash("sha256").update("roles").digest("hex") }],
    })
  })

  it("adds nothing when the save before Add to chat is refused, and shows the reason in the Save row", async () => {
    const onSave = vi.fn()
    const onAddContext = vi.fn<AddWorkspaceContext>(async () => undefined)
    const addToChat = addEditedToChat(onSave, onAddContext)
    // Markup the editor never writes, as a browser extension might.
    element("s3-b1").setAttribute("onclick", "alert(1)")
    addToChat()

    expect(await screen.findByText("This change adds a script trigger, which the deck doesn’t allow.")).toBeInTheDocument()
    expect(onSave).not.toHaveBeenCalled()
    expect(onAddContext).not.toHaveBeenCalled()
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
  })

  it("keeps the current slide on the canvas when Cancel discards an edit with the bubble open", () => {
    renderEditor()
    const bullet = element("s3-b2")
    fireEvent.click(bullet)
    type(bullet, bullet.lastChild!, " roles open longer than 60 days QA")
    const edited = element("s3-b2").lastChild!
    select([edited, 1], [edited, 6])
    expect(screen.getByRole("toolbar", { name: "Selection" })).toBeInTheDocument()

    // Cancel's removal of the selected text is the browser's selectionchange.
    vi.spyOn(document, "getSelection").mockReturnValue(null)
    vi.spyOn(window, "getSelection").mockReturnValue(null)
    discardDraft()
    act(() => {
      document.dispatchEvent(new Event("selectionchange"))
    })

    expect(screen.queryByRole("toolbar", { name: "Selection" })).toBeNull()
    expect(element("s3-b2")).toHaveTextContent("Backfills: 6 roles open longer than 60 days")
    expect(canvas().querySelector('section[data-slide="3"]')).toBeVisible()
    expect(canvas().querySelector('section[data-slide="2"]')).not.toBeVisible()
  })

  it("refuses a javascript: link and accepts an https one", async () => {
    renderEditor()
    const tail = element("s3-b2").lastChild!
    select([tail, 1], [tail, 6])

    fireEvent.click(screen.getByRole("button", { name: "Link" }))
    const dialog = await screen.findByRole("dialog", { name: "Link" })
    fireEvent.change(within(dialog).getByLabelText("URL"), { target: { value: "javascript:alert(1)" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Add link" }))

    expect(within(dialog).getByRole("alert")).toHaveTextContent("Use an http, https or mailto link.")
    expect(element("s3-b2").querySelector("a")).toBeNull()

    fireEvent.change(within(dialog).getByLabelText("URL"), { target: { value: "https://intranet.northwind.example/backfills" } })
    fireEvent.click(within(dialog).getByRole("button", { name: "Add link" }))

    expect(element("s3-b2").querySelector("a")).toHaveAttribute("href", "https://intranet.northwind.example/backfills")
    expect(element("s3-b2").querySelector("a")).toHaveTextContent("roles")
  })

  // A caret before "luntary" in s3-b3, as the composed range or as the selection's live range.
  function caretIn(text: Text, path: "composed" | "live") {
    const live = document.createRange()
    live.setStart(text, 2)
    const collapse = vi.fn()
    const selection = {
      rangeCount: 1,
      ...(path === "composed"
        ? { getComposedRanges: () => [new StaticRange({ startContainer: text, startOffset: 2, endContainer: text, endOffset: 2 })] }
        : {}),
      getRangeAt: () => (path === "live" ? live : null),
      removeAllRanges: () => {},
      collapse,
    } as unknown as Selection
    vi.spyOn(document, "getSelection").mockReturnValue(selection)
    vi.spyOn(window, "getSelection").mockReturnValue(selection)
    return { live, collapse }
  }

  it.each(["composed", "live"] as const)("puts the caret after pasted text on the %s range, so typing follows it", async (path) => {
    const onSave = renderEditor()
    const bullet = element("s3-b3")
    fireEvent.click(bullet)
    const { live, collapse } = caretIn(bullet.firstChild as Text, path)

    fireEvent.paste(bullet, { clipboardData: { getData: () => "XY" } })

    const [node, offset] = collapse.mock.calls[0] as [Text, number]
    expect(node.data.slice(0, offset)).toBe("XY")
    if (path === "live") {
      expect(live.collapsed).toBe(true)
      expect([live.startContainer, live.startOffset]).toEqual([node, offset])
    }
    // The browser types at the caret.
    node.insertData(offset, "Z")
    fireEvent.input(bullet)
    const { ops } = await saveOps(onSave)
    expect(ops[0].html).toBe("VoXYZluntary turnover: <strong>2.9%</strong> for the quarter, against a 3.0% target")
  })
})

const OPEN_LONGER = {
  kind: "set_text",
  id: "s3-b2",
  html: "Backfills: <strong>6</strong> roles open longer than 90 days",
}

function editBackfills() {
  const bullet = element("s3-b2")
  fireEvent.click(bullet)
  type(bullet, bullet.lastChild!, " roles open longer than 90 days")
}

describe("deck conflict and Return to editor", () => {
  // Save meets a newer revision; Return to editor; Save again.
  async function returnAfterConflict(latestContent: string, edit = editBackfills) {
    const current = deckRevision("revision-b", 2, latestContent)
    const onSave = vi.fn()
      .mockRejectedValueOnce(new CandidateApiError("The file changed.", 409, "stale_base_revision", current))
      .mockResolvedValueOnce({ artifact: deckAt(deckRevision("revision-c", 3, latestContent)) })
    const onDirtyChange = vi.fn()
    render(
      <FileViewerPane
        artifact={deckArtifact()}
        requestedTitle="q3-workforce-plan.html"
        loading={false}
        error={null}
        editable
        onSave={onSave}
        onDirtyChange={onDirtyChange}
        onClose={vi.fn()}
      />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    edit()
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    const conflict = await screen.findByRole("alert")
    fireEvent.click(within(conflict).getByRole("button", { name: "Return to editor" }))
    return { onSave, onDirtyChange }
  }

  function reportRows(): string[][] {
    const [, ...rows] = within(screen.getByRole("alert")).getAllByRole("row")
    return rows.map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent ?? ""))
  }

  const withoutItem = (id: string, content = SAMPLE) => content.replace(new RegExp(`\\s*<li data-id="${id}">.*?</li>`), "")

  // Enter at the end of an item, then typing in the new one.
  function addItemAfter(id: string, text: string): HTMLElement {
    const item = element(id)
    fireEvent.click(item)
    fireEvent.keyDown(item, { key: "Enter" })
    const added = item.nextElementSibling as HTMLElement
    added.append(text)
    fireEvent.input(added)
    return added
  }

  async function saveIntoConflictAndReturn() {
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    fireEvent.click(await screen.findByRole("button", { name: "Return to editor" }))
  }

  function staleBase(id: string, number: number, content: string) {
    return new CandidateApiError("The file changed.", 409, "stale_base_revision", deckRevision(id, number, content))
  }

  it("keeps an edit of an element the latest revision deleted, dirty until Cancel", async () => {
    const { onDirtyChange } = await returnAfterConflict(withoutItem("s3-b2"))

    expect(element("s3-b2")).toBeNull()
    expect(reportRows()).toEqual([["Slide 3", "Backfills: 6 roles open longer than 90 days", "—"]])
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    expect(onDirtyChange.mock.calls).toEqual([[true]])
    // Nothing is left in the draft to save.
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")

    discardDraft()

    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByText("Saved · revision 2")).toBeInTheDocument()
    expect(onDirtyChange.mock.calls).toEqual([[true], [false]])
  })

  it("keeps an earlier unresolved new item when a later new item would take its id", async () => {
    const withoutB4 = withoutItem("s3-b4")
    const onSave = vi.fn()
      .mockRejectedValueOnce(staleBase("revision-b", 2, withoutB4))
      .mockRejectedValueOnce(staleBase("revision-c", 3, withoutItem("s3-b3", withoutB4)))
    render(
      <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable onSave={onSave} onClose={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))

    expect(addItemAfter("s3-b4", "First agency item")).toHaveAttribute("data-id", "s3-e1")
    await saveIntoConflictAndReturn()
    // s3-e1 is in neither the saved deck nor the draft now, but the report holds it.
    expect(addItemAfter("s3-b3", "Second agency item")).toHaveAttribute("data-id", "s3-e2")
    await saveIntoConflictAndReturn()

    expect(reportRows()).toEqual([
      ["Slide 3", "First agency item", "—"],
      ["Slide 3", "Second agency item", "—"],
    ])
  })

  it("keeps two unresolved edits of one element id from different rounds", async () => {
    const withoutB2 = withoutItem("s3-b2")
    const readded = withoutB2.replace('<li data-id="s3-b3">', '<li data-id="s3-b2">Backfills reopened</li><li data-id="s3-b3">')
    const onSave = vi.fn()
      .mockRejectedValueOnce(staleBase("revision-b", 2, withoutB2))
      .mockRejectedValueOnce(staleBase("revision-d", 4, withoutB2))
    const props = { requestedTitle: "q3-workforce-plan.html", loading: false, error: null, editable: true, onSave, onClose: vi.fn() }
    const view = render(<FileViewerPane artifact={deckArtifact()} {...props} />)
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    editBackfills()
    await saveIntoConflictAndReturn()
    // The assistant adds an element with the same id again; the candidate edits it.
    view.rerender(<FileViewerPane artifact={deckAt(deckRevision("revision-c", 3, readded))} {...props} />)
    const again = element("s3-b2")
    fireEvent.click(again)
    type(again, again.lastChild!, "Backfills reopened twice")
    await saveIntoConflictAndReturn()

    expect(reportRows()).toEqual([
      ["Slide 3", "Backfills: 6 roles open longer than 90 days", "—"],
      ["Slide 3", "Backfills reopened twice", "—"],
    ])
  })

  it("saves the changes that apply and keeps the one whose anchor is gone, dirty until Cancel", async () => {
    const { onSave, onDirtyChange } = await returnAfterConflict(withoutItem("s3-b4"), () => {
      editBackfills()
      addItemAfter("s3-b4", "Agency staff: 40 from November")
    })

    expect(reportRows()).toEqual([["Slide 3", "Agency staff: 40 from November", "—"]])
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1][0].ops).toEqual([{ ...OPEN_LONGER, expected_text: "Backfills: 6 roles open longer than 60 days" }])
    await vi.waitFor(() => expect(screen.queryByText("Saving revision…")).toBeNull())
    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    expect(reportRows()).toEqual([["Slide 3", "Agency staff: 40 from November", "—"]])
    expect(screen.getByRole("button", { name: /^Save/ })).toHaveAttribute("aria-disabled", "true")
    // Dirty from the first edit through the save: one notification.
    expect(onDirtyChange.mock.calls).toEqual([[true]])

    discardDraft()

    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByText("Saved · revision 3")).toBeInTheDocument()
    expect(onDirtyChange.mock.calls).toEqual([[true], [false]])
  })

  it("moves the draft onto the latest revision, so the retry saves on it", async () => {
    const { onSave } = await returnAfterConflict(SAMPLE.replace("Net change:", "Net change in Q3:"))

    expect(element("s3-b1")).toHaveTextContent("Net change in Q3: +21 FTE")
    expect(element("s3-b2")).toHaveTextContent("90 days")
    expect(screen.queryByRole("alert")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1][0]).toEqual({
      base_revision_id: "revision-b",
      client_save_id: expect.any(String),
      ops: [{ ...OPEN_LONGER, expected_text: "Backfills: 6 roles open longer than 60 days" }],
    })
    expect(onSave.mock.calls[1][0].client_save_id).not.toBe(onSave.mock.calls[0][0].client_save_id)
    expect(await screen.findByText("Saved · revision 3")).toBeInTheDocument()
  })

  it("reports an element both sides changed, and keeps the candidate's version of it", async () => {
    const { onSave } = await returnAfterConflict(SAMPLE.replace("Backfills:", "Open backfills:"))

    expect(reportRows()).toEqual([[
      "Slide 3",
      "Backfills: 6 roles open longer than 90 days",
      "Open backfills: 6 roles open longer than 60 days",
    ]])
    expect(element("s3-b2")).toHaveTextContent("Backfills: 6 roles open longer than 90 days")
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(2))
    expect(onSave.mock.calls[1][0].ops).toEqual([{ ...OPEN_LONGER, expected_text: "Open backfills: 6 roles open longer than 60 days" }])
  })
})

describe("the revision a deck selection names", () => {
  const ATTRITION = SAMPLE.replace("Voluntary turnover", "Voluntary attrition")

  async function addToChat(onAddContext: ReturnType<typeof vi.fn>, start: number, end: number) {
    const text = element("s3-b3").firstChild!
    select([text, start], [text, end])
    fireEvent.click(within(screen.getByRole("toolbar", { name: "Selection" })).getByRole("button", { name: "Add to chat" }))
    await vi.waitFor(() => expect(onAddContext).toHaveBeenCalledTimes(1))
    return onAddContext.mock.calls[0][0]
  }

  it("adds nothing while the assistant's newer revision waits: the save first meets it in the conflict view", async () => {
    const onAddContext = vi.fn(async () => undefined)
    const onSave = vi.fn().mockRejectedValue(new CandidateApiError("The file changed.", 409, "stale_base_revision", deckRevision("revision-b", 2, ATTRITION)))
    const props = { requestedTitle: "q3-workforce-plan.html", loading: false, error: null, editable: true, onSave, onAddContext, onClose: vi.fn() }
    const view = render(<FileViewerPane artifact={deckArtifact()} {...props} />)
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    editBackfills()
    view.rerender(<FileViewerPane artifact={deckAt(deckRevision("revision-b", 2, ATTRITION))} {...props} />)

    const text = element("s3-b3").firstChild!
    select([text, 0], [text, 18])
    fireEvent.click(within(screen.getByRole("toolbar", { name: "Selection" })).getByRole("button", { name: "Add to chat" }))

    expect(await screen.findByRole("button", { name: "Return to editor" })).toBeInTheDocument()
    expect(onSave.mock.calls[0][0]).toMatchObject({ base_revision_id: "revision-a" })
    expect(onAddContext).not.toHaveBeenCalled()
  })

  it("names the revision its save makes after Return to editor", async () => {
    const onAddContext = vi.fn(async () => undefined)
    const onSave = vi.fn()
      .mockRejectedValueOnce(new CandidateApiError("The file changed.", 409, "stale_base_revision", deckRevision("revision-b", 2, ATTRITION)))
      .mockResolvedValueOnce({ artifact: deckAt(deckRevision("revision-c", 3, ATTRITION)) })
    render(
      <FileViewerPane artifact={deckArtifact()} requestedTitle="q3-workforce-plan.html" loading={false} error={null} editable onSave={onSave} onAddContext={onAddContext} onClose={vi.fn()} />,
    )
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    editBackfills()
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    fireEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Return to editor" }))

    expect(screen.getByText("Unsaved changes")).toBeInTheDocument()
    expect(await addToChat(onAddContext, 10, 19)).toMatchObject({
      source_revision_id: "revision-c",
      source_content_hash: "c".repeat(64),
      segments: [{ text_node_id: "s3-b3", start_utf16: 10, end_utf16: 19, quote_sha256: createHash("sha256").update("attrition").digest("hex") }],
    })
    expect(onSave.mock.calls[1][0]).toMatchObject({ base_revision_id: "revision-b" })
  })

  it("drops a focused bubble when a newer revision replaces a clean deck", () => {
    const onAddContext = vi.fn(async () => undefined)
    const props = { requestedTitle: "q3-workforce-plan.html", loading: false, error: null, editable: true, onSave: vi.fn(), onAddContext, onClose: vi.fn() }
    const view = render(<FileViewerPane artifact={deckArtifact()} {...props} />)
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const text = element("s3-b3").firstChild!
    select([text, 0], [text, 18])
    act(() => within(screen.getByRole("toolbar", { name: "Selection" })).getByRole("button", { name: "Add to chat" }).focus())

    view.rerender(<FileViewerPane artifact={deckAt(deckRevision("revision-b", 2, ATTRITION))} {...props} />)

    expect(element("s3-b3")).toHaveTextContent("Voluntary attrition")
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull()
  })
})
