import { createHash } from "node:crypto"

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ContextSelectionSurface } from "@/components/candidate/cowork/context-selection"

afterEach(() => {
  cleanup()
  window.getSelection()?.removeAllRanges()
  delete (Range.prototype as Partial<Range>).getClientRects
})

type Line = { left: number; top: number; width: number; height: number }

// jsdom lays nothing out, so a Range reports no line boxes: these stand in for
// the ones a browser returns, one per rendered line of the selection.
function stubLines(lines: Line[]) {
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => lines.map(({ left, top, width, height }) => ({
      left, top, width, height, x: left, y: top, right: left + width, bottom: top + height, toJSON: () => ({}),
    }) as DOMRect),
  })
}

function selectPlain(text: string) {
  render(
    <ContextSelectionSurface
      source={{
        sourceKind: "assistant_message",
        sourceId: "message-1",
        sourceRevisionId: null,
        sourceText: text,
        textNodeId: "message-body",
        selectionMode: "plain",
      }}
      onAdd={vi.fn(async () => undefined)}
    >
      <p>{text}</p>
    </ContextSelectionSurface>,
  )
  const paragraph = screen.getByText(text)
  selectRange(paragraph, 0, paragraph, text.length)
  fireEvent.pointerUp(paragraph)
  return screen.getByRole("button", { name: "Add to chat" }).closest<HTMLElement>("[data-context-selection-action]")!
}

function hash(value: string): string {
  return createHash("sha256").update(value).digest("hex")
}

function selectRange(
  startElement: Element,
  start: number,
  endElement: Element,
  end: number,
) {
  const range = document.createRange()
  range.setStart(startElement.firstChild!, start)
  range.setEnd(endElement.firstChild!, end)
  const selection = window.getSelection()!
  selection.removeAllRanges()
  selection.addRange(range)
}

describe("ContextSelectionSurface", () => {
  it("waits for a deliberate Add to chat click and sends UTF-16 hashes", async () => {
    const add = vi.fn(async () => undefined)
    render(
      <ContextSelectionSurface
        source={{
          sourceKind: "assistant_message",
          sourceId: "message-1",
          sourceRevisionId: null,
          sourceText: "Hi 😀 plan",
          textNodeId: "message-body",
          selectionMode: "plain",
        }}
        onAdd={add}
      >
        <p>Hi 😀 plan</p>
      </ContextSelectionSurface>,
    )
    const paragraph = screen.getByText("Hi 😀 plan")
    selectRange(paragraph, 3, paragraph, 10)

    expect(add).not.toHaveBeenCalled()
    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull()

    fireEvent.pointerUp(paragraph)
    expect(add).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(add).toHaveBeenCalledTimes(1))
    expect(add).toHaveBeenCalledWith({
      context_item_id: expect.any(String),
      source_kind: "assistant_message",
      source_id: "message-1",
      source_revision_id: null,
      source_content_hash: hash("Hi 😀 plan"),
      segments: [{
        text_node_id: "message-body",
        start_utf16: 3,
        end_utf16: 10,
        quote_sha256: hash("😀 plan"),
      }],
    })
  })

  it("maps a selection across ordered document blocks", async () => {
    const add = vi.fn(async () => undefined)
    render(
      <ContextSelectionSurface
        source={{
          sourceKind: "artifact_revision",
          sourceId: "artifact-1",
          sourceRevisionId: "revision-1",
          sourceContentHash: "saved-content-hash",
          selectionMode: "document",
        }}
        onAdd={add}
      >
        <p data-document-block-id="first">First</p>
        <p data-document-block-id="second">second</p>
      </ContextSelectionSurface>,
    )
    const first = screen.getByText("First")
    const second = screen.getByText("second")
    selectRange(first, 1, second, 2)
    fireEvent.pointerUp(second)
    fireEvent.click(screen.getByRole("button", { name: "Add to chat" }))

    await waitFor(() => expect(add).toHaveBeenCalledTimes(1))
    expect(add).toHaveBeenCalledWith(expect.objectContaining({
      source_content_hash: "saved-content-hash",
      segments: [
        { text_node_id: "first", start_utf16: 1, end_utf16: 5, quote_sha256: hash("irst") },
        { text_node_id: "second", start_utf16: 0, end_utf16: 2, quote_sha256: hash("se") },
      ],
    }))
  })

  it("centres the toolbar above the first line of a selection that wraps", () => {
    // L185. The union of the two lines is far wider than the second line, so a
    // box built from it would sit off to the right of where the selection ends.
    stubLines([
      { left: 300, top: 200, width: 400, height: 24 },
      { left: 32, top: 224, width: 120, height: 24 },
    ])
    const toolbar = selectPlain("Option 2: Single room all day")

    // Top-centre point: 8 px above the first line, less the 36 px toolbar.
    expect(toolbar.style.left).toBe("500px")
    expect(toolbar.style.top).toBe("156px")
    expect(toolbar).toHaveClass("-translate-x-1/2")
  })

  it("puts the toolbar under the last line when the room above the first line is inside the top bar", () => {
    // L192. Above the first line it would start at 26 px, over the 48 px top bar.
    stubLines([
      { left: 100, top: 70, width: 600, height: 24 },
      { left: 200, top: 94, width: 100, height: 24 },
    ])
    const toolbar = selectPlain("Option 2: Single room all day")

    expect(toolbar.style.left).toBe("250px")
    expect(toolbar.style.top).toBe("126px")
  })

  it("keeps the toolbar under the top bar when the selection has scrolled up behind it", () => {
    stubLines([{ left: 100, top: 12, width: 200, height: 24 }])
    const toolbar = selectPlain("16:30")

    // 48 px top bar and 8 px margin; 8 px under the line would be 44 px.
    expect(toolbar.style.top).toBe("56px")
  })

  it("keeps the toolbar on screen over the last line when the selection fills the window", () => {
    // The accepted overlap: no room above the first line (inside the top bar's
    // reach) and none below the last line, so the bottom clamp holds the toolbar
    // in the 768 px window and it covers the last line.
    stubLines([
      { left: 100, top: 70, width: 600, height: 24 },
      { left: 200, top: 740, width: 100, height: 24 },
    ])
    const toolbar = selectPlain("Option 2: Single room all day")

    // 768 px window, 8 px margin, 36 px toolbar.
    expect(toolbar.style.left).toBe("250px")
    expect(toolbar.style.top).toBe("724px")
  })

  it("keeps the toolbar inside the viewport at its right edge", () => {
    stubLines([{ left: 940, top: 300, width: 80, height: 24 }])
    const toolbar = selectPlain("16:30")

    // 1024 px wide, 8 px margin, 64 px half toolbar.
    expect(toolbar.style.left).toBe("952px")
  })

  it.each([
    ["is cleared by a click elsewhere", () => window.getSelection()!.removeAllRanges()],
    ["collapses", () => window.getSelection()!.collapseToEnd()],
    ["moves outside the surface", () => {
      const elsewhere = screen.getByText("Elsewhere")
      selectRange(elsewhere, 0, elsewhere, 5)
    }],
  ])("hides the toolbar when its selection %s", async (_change, change) => {
    render(
      <>
        <ContextSelectionSurface
          source={{
            sourceKind: "assistant_message",
            sourceId: "message-1",
            sourceRevisionId: null,
            sourceText: "Option 2: Single room all day",
            textNodeId: "message-body",
            selectionMode: "plain",
          }}
          onAdd={vi.fn(async () => undefined)}
        >
          <p>Option 2: Single room all day</p>
        </ContextSelectionSurface>
        <p>Elsewhere</p>
      </>,
    )
    const paragraph = screen.getByText("Option 2: Single room all day")
    selectRange(paragraph, 0, paragraph, 8)
    fireEvent.pointerUp(paragraph)
    expect(screen.getByRole("button", { name: "Add to chat" })).toBeInTheDocument()

    change()
    fireEvent.pointerUp(screen.getByText("Elsewhere"))

    await waitFor(() => expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull())
  })

  it("hides the toolbar when a refresh replaces the selected text", async () => {
    const view = (text: string) => (
      <ContextSelectionSurface
        source={{
          sourceKind: "assistant_message",
          sourceId: "message-1",
          sourceRevisionId: null,
          sourceText: text,
          textNodeId: "message-body",
          selectionMode: "plain",
        }}
        onAdd={vi.fn(async () => undefined)}
      >
        <p>{text}</p>
      </ContextSelectionSurface>
    )
    const { rerender } = render(view("Option 2: Single room all day"))
    const paragraph = screen.getByText("Option 2: Single room all day")
    selectRange(paragraph, 0, paragraph, 8)
    fireEvent.pointerUp(paragraph)
    expect(screen.getByRole("button", { name: "Add to chat" })).toBeInTheDocument()

    // The refresh rewrites the text node, so the live selection and the stored
    // copy of its range both collapse to the same point.
    rerender(view("Option 3: Two rooms"))
    expect(window.getSelection()!.isCollapsed).toBe(true)

    await waitFor(() => expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull())
  })

  it("keeps the toolbar for a keyboard user who tabs from the selection to it", async () => {
    const add = vi.fn(async () => undefined)
    render(
      <ContextSelectionSurface
        source={{
          sourceKind: "assistant_message",
          sourceId: "message-1",
          sourceRevisionId: null,
          sourceText: "Option 2: Single room all day",
          textNodeId: "message-body",
          selectionMode: "plain",
        }}
        onAdd={add}
      >
        <p>Option 2: Single room all day</p>
      </ContextSelectionSurface>,
    )
    const paragraph = screen.getByText("Option 2: Single room all day")
    selectRange(paragraph, 0, paragraph, 8)
    fireEvent.keyUp(paragraph, { key: "ArrowRight", shiftKey: true })
    const button = screen.getByRole("button", { name: "Add to chat" })

    button.focus()
    fireEvent.keyUp(button, { key: "Tab" })
    expect(button).toHaveFocus()
    fireEvent.click(button)

    await waitFor(() => expect(add).toHaveBeenCalledWith(expect.objectContaining({
      segments: [expect.objectContaining({ start_utf16: 0, end_utf16: 8 })],
    })))
  })

  it("fails closed when rendered plain text is not unique in its source", () => {
    const add = vi.fn(async () => undefined)
    render(
      <ContextSelectionSurface
        source={{
          sourceKind: "assistant_message",
          sourceId: "message-1",
          sourceRevisionId: null,
          sourceText: "repeat repeat",
          textNodeId: "message-body",
          selectionMode: "plain",
        }}
        onAdd={add}
      >
        <p><span>repeat</span> <span>repeat</span></p>
      </ContextSelectionSurface>,
    )
    const repeated = screen.getAllByText("repeat")[0]
    selectRange(repeated, 0, repeated, 6)
    fireEvent.pointerUp(repeated)

    expect(screen.queryByRole("button", { name: "Add to chat" })).toBeNull()
    expect(add).not.toHaveBeenCalled()
  })
})
