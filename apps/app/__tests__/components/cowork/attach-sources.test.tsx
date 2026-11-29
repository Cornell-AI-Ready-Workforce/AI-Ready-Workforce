/**
 * The composer's + source list, tray, and drop (L346, L531, L591): the list opens
 * inside the composer, a row toggles a file in the tray, the arrow keys and Enter
 * work the list, and a source dropped from Files joins the tray once. Picked
 * files show as tinted, checked rows and a count line while the list is open,
 * and as chips, two rows at most and then "+N", once it closes. The keyboard
 * cursor shows only after an arrow key (L706).
 */

import { useState } from "react"
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest"
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"

import { ATTACHED_COUNT_LINE, MoreFilesChip, SOURCE_DRAG_TYPE, type AttachableSource } from "@/components/candidate/cowork/attach-sources"
import { Composer } from "@/components/candidate/cowork/chat-composer"
import type { CandidateWorkspaceContextItem } from "@/lib/aiw/types"

afterEach(cleanup)

function source(artifactId: string, name: string): AttachableSource {
  return { artifactId, name, ext: name.split(".").at(-1) ?? "", updatedAt: "", href: "#", status: "source" }
}

const SOURCES = [
  source("source-brief", "sources/brief.csv"),
  source("source-notes", "sources/notes.md"),
  source("source-plan", "sources/plan.md"),
]

// An Add to chat chip and a queued message: the rows above the draft that are not files.
const CONTEXT_ITEM = {
  context_item_id: "11111111-1111-4111-8111-111111111111",
  tenant_id: "tenant-a",
  session_id: "session-1",
  created_by_subject: "candidate-1",
  source_kind: "artifact_revision",
  source_id: "source-notes",
  source_revision_id: "revision-1",
  source_content_hash: "1".repeat(64),
  segments: [{ text_node_id: "content", start_utf16: 0, end_utf16: 8, quote_sha256: "2".repeat(64) }],
  source_label: "sources/notes.md",
  resolved_quote: "Thursday",
  created_at: "2026-07-05T10:00:06Z",
  removed_at: null,
  consumed_by_request_message_id: null,
} as CandidateWorkspaceContextItem

function Harness({
  sources = SOURCES,
  disabled = false,
  otherRows = false,
}: {
  sources?: AttachableSource[]
  disabled?: boolean
  otherRows?: boolean
}) {
  const [attachedIds, setAttachedIds] = useState<string[]>([])
  return (
    <>
      <button type="button">Outside</button>
      <Composer
        onSend={vi.fn()}
        disabled={disabled}
        attachments={{ sources, attachedIds, onChange: setAttachedIds }}
        {...(otherRows ? { contextItems: [CONTEXT_ITEM], onRemoveContext: vi.fn(), queuedDraft: "Next question", onQueueChange: vi.fn() } : {})}
      />
    </>
  )
}

const plus = () => screen.getByRole("button", { name: "Attach sources" })
const list = () => screen.queryByRole("listbox", { name: "Sources" })
const option = (name: string) => screen.getByRole("option", { name })
const form = () => screen.getByLabelText("Ask the AI Assistant").closest("form")!

function openList() {
  fireEvent.click(plus())
  return list()!
}

const countLine = (count: number) => ATTACHED_COUNT_LINE.replace("{count}", String(count))

function closeList() {
  fireEvent.keyDown(list()!, { key: "Escape" })
}

function dragData(artifactId: string) {
  return { dataTransfer: { types: [SOURCE_DRAG_TYPE], getData: () => artifactId, dropEffect: "none" } }
}

describe("Composer source list", () => {
  it("opens from + inside the composer with focus, and + closes it again", () => {
    render(<Harness />)
    expect(list()).toBeNull()
    expect(plus()).toHaveAttribute("aria-expanded", "false")

    const listbox = openList()
    expect(form()).toContainElement(listbox)
    expect(listbox).toHaveFocus()
    expect(plus()).toHaveAttribute("aria-expanded", "true")
    expect(within(listbox).getAllByRole("option").map((row) => row.getAttribute("aria-label"))).toEqual([
      "brief.csv",
      "notes.md",
      "plan.md",
    ])

    fireEvent.click(plus())
    expect(list()).toBeNull()
  })

  it("closes on Esc and returns focus to +", () => {
    render(<Harness />)
    fireEvent.keyDown(openList(), { key: "Escape" })
    expect(list()).toBeNull()
    expect(plus()).toHaveFocus()
  })

  it("closes on a press outside the list and +, and stays open for a press inside", () => {
    render(<Harness />)
    openList()
    fireEvent.pointerDown(option("notes.md"))
    expect(list()).not.toBeNull()
    fireEvent.pointerDown(screen.getByRole("button", { name: "Outside" }))
    expect(list()).toBeNull()

    openList()
    fireEvent.pointerDown(screen.getByLabelText("Ask the AI Assistant"))
    expect(list()).toBeNull()
  })

  it("stays open for a press on the rows above the draft", () => {
    render(<Harness otherRows />)
    openList()
    fireEvent.pointerDown(screen.getByRole("button", { name: "Remove context from notes.md: Thursday" }))
    expect(list()).not.toBeNull()
    fireEvent.pointerDown(screen.getByText("Queued"))
    expect(list()).not.toBeNull()
    fireEvent.pointerDown(screen.getByRole("button", { name: "Remove queued message" }))
    expect(list()).not.toBeNull()
  })

  it("attaches a clicked row, removes it on a second click, and stays open", () => {
    render(<Harness />)
    openList()

    fireEvent.click(option("brief.csv"))
    expect(option("brief.csv")).toHaveAttribute("aria-selected", "true")
    // L591: while the list is open the pick is a check and a count, not a chip.
    expect(screen.queryByLabelText("Chat context")).toBeNull()
    expect(screen.getByText(countLine(1))).toBeInTheDocument()

    fireEvent.click(option("brief.csv"))
    expect(option("brief.csv")).toHaveAttribute("aria-selected", "false")
    expect(screen.getByText(countLine(0))).toBeInTheDocument()
    expect(list()).not.toBeNull()
  })

  it("removes a tray file with its chip's remove button", () => {
    render(<Harness />)
    openList()
    fireEvent.click(option("plan.md"))
    closeList()
    fireEvent.click(screen.getByRole("button", { name: "Remove plan.md" }))
    expect(screen.queryByRole("button", { name: "Remove plan.md" })).toBeNull()
    expect(within(openList()).getByRole("option", { name: "plan.md" })).toHaveAttribute("aria-selected", "false")
  })

  it("highlights no row on open and shows the cursor ring only after an arrow key", () => {
    render(<Harness />)
    const listbox = openList()
    const ringed = () => within(listbox).getAllByRole("option").filter((row) => row.className.includes("inset_0_0_0_1.5px"))
    expect(listbox).not.toHaveAttribute("aria-activedescendant")
    expect(ringed()).toEqual([])
    expect(within(listbox).getAllByRole("option").filter((row) => row.classList.contains("bg-[var(--color-accent-tint)]"))).toEqual([])

    // Enter with no cursor shown picks nothing.
    fireEvent.keyDown(listbox, { key: "Enter" })
    expect(within(listbox).queryAllByRole("option", { selected: true })).toEqual([])

    fireEvent.keyDown(listbox, { key: "ArrowDown" })
    expect(listbox).toHaveAttribute("aria-activedescendant", option("brief.csv").id)
    expect(ringed()).toEqual([option("brief.csv")])
  })

  it("shows the first arrow's cursor on the last row for ArrowUp", () => {
    render(<Harness />)
    const listbox = openList()
    fireEvent.keyDown(listbox, { key: "ArrowUp" })
    expect(listbox).toHaveAttribute("aria-activedescendant", option("plan.md").id)
  })

  it("hides the cursor on a click, and the next arrow shows it on the clicked row", () => {
    render(<Harness />)
    const listbox = openList()
    fireEvent.keyDown(listbox, { key: "ArrowDown" })
    fireEvent.click(option("notes.md"))
    expect(listbox).not.toHaveAttribute("aria-activedescendant")
    fireEvent.keyDown(listbox, { key: "Enter" })
    expect(option("notes.md")).toHaveAttribute("aria-selected", "true")

    fireEvent.keyDown(listbox, { key: "ArrowDown" })
    expect(listbox).toHaveAttribute("aria-activedescendant", option("notes.md").id)
  })

  it("moves through the rows with the arrow keys and attaches the cursor row on Enter", () => {
    render(<Harness />)
    const listbox = openList()
    // The cursor row is the focus cue: the global scroll-region ring would cross the composer's corners.
    expect(listbox).toHaveClass("outline-none")
    expect(listbox).not.toHaveClass("ops-scroll-region")

    fireEvent.keyDown(listbox, { key: "ArrowDown" })
    fireEvent.keyDown(listbox, { key: "ArrowDown" })
    expect(listbox).toHaveAttribute("aria-activedescendant", option("notes.md").id)
    fireEvent.keyDown(listbox, { key: "Enter" })
    expect(option("notes.md")).toHaveAttribute("aria-selected", "true")

    fireEvent.keyDown(listbox, { key: "ArrowUp" })
    fireEvent.keyDown(listbox, { key: "ArrowUp" })
    expect(listbox).toHaveAttribute("aria-activedescendant", option("plan.md").id)
    fireEvent.keyDown(listbox, { key: "Enter" })
    expect(option("plan.md")).toHaveAttribute("aria-selected", "true")
    expect(list()).not.toBeNull()
  })

  it("marks a picked row with aria-selected, the tint and the accent bar, and no label", () => {
    render(<Harness />)
    openList()
    fireEvent.click(option("notes.md"))
    const picked = option("notes.md")
    expect(picked).toHaveAttribute("aria-selected", "true")
    expect(picked).toHaveClass("bg-[var(--color-accent-tint)]", "font-medium", "before:bg-[var(--color-accent)]")
    expect(picked).toHaveTextContent(/^notes\.md$/)
    expect(option("brief.csv")).toHaveAttribute("aria-selected", "false")
    expect(option("brief.csv")).not.toHaveClass("bg-[var(--color-accent-tint)]")
    expect(option("brief.csv")).toHaveClass("hover:bg-[var(--color-accent-tint)]/50")
  })
})

describe("Composer drop from Files", () => {
  it("attaches a dropped source once and ignores an id that is not a listed source", () => {
    render(<Harness />)

    fireEvent.dragOver(form(), dragData("source-brief"))
    expect(screen.getByText("Drop to attach")).toBeInTheDocument()
    fireEvent.drop(form(), dragData("source-brief"))
    expect(screen.queryByText("Drop to attach")).toBeNull()
    expect(screen.getAllByRole("button", { name: "Remove brief.csv" })).toHaveLength(1)
    expect(screen.getByLabelText("Ask the AI Assistant")).toHaveFocus()

    fireEvent.drop(form(), dragData("source-brief"))
    expect(screen.getAllByRole("button", { name: "Remove brief.csv" })).toHaveLength(1)

    fireEvent.drop(form(), dragData("output-memo"))
    expect(within(screen.getByLabelText("Chat context")).getAllByRole("button")).toHaveLength(1)
  })

  it("adds a dropped source as a check and to the count line while the list is open, with no chip", () => {
    render(<Harness />)
    openList()
    fireEvent.drop(form(), dragData("source-brief"))
    expect(option("brief.csv")).toHaveAttribute("aria-selected", "true")
    expect(screen.getByText(countLine(1))).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Remove brief.csv" })).toBeNull()
    expect(screen.queryByLabelText("Chat context")).toBeNull()
  })

  it("ignores a drag that carries no source", () => {
    render(<Harness />)
    const files = { dataTransfer: { types: ["Files"], getData: () => "", dropEffect: "none" } }
    fireEvent.dragOver(form(), files)
    fireEvent.drop(form(), files)
    expect(screen.queryByText("Drop to attach")).toBeNull()
    expect(screen.queryByLabelText("Chat context")).toBeNull()
  })

  it("disables + and the drop while the composer is disabled, and + without sources", () => {
    render(<Harness disabled />)
    expect(plus()).toBeDisabled()
    fireEvent.dragOver(form(), dragData("source-brief"))
    fireEvent.drop(form(), dragData("source-brief"))
    expect(screen.queryByLabelText("Chat context")).toBeNull()

    cleanup()
    render(<Harness sources={[]} />)
    expect(plus()).toBeDisabled()
  })
})

describe("Composer picked files (L591)", () => {
  const TEN = Array.from({ length: 10 }, (_, index) => source(`source-${index}`, `sources/file-${index}.md`))
  const chips = () => screen.queryAllByRole("button", { name: /^Remove file-/ })
  const box = () => list()!.closest(".max-h-\\[300px\\]")

  // jsdom lays nothing out: give the tray row 400 px, room for two capped chips a row.
  function withRowWidth(width: number) {
    const spy = vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.getAttribute("aria-label") === "Chat context" ? width : 0
    })
    onTestFinished(() => spy.mockRestore())
  }

  function pick(count: number) {
    openList()
    TEN.slice(0, count).forEach((_, index) => fireEvent.click(option(`file-${index}.md`)))
  }

  it("keeps the open list at full height with checks and a count line for 0, 2 and 8 picks, and no chip", () => {
    render(<Harness sources={TEN} />)
    openList()
    for (const count of [0, 2, 8]) {
      TEN.slice(0, count).forEach((_, index) => {
        if (option(`file-${index}.md`).getAttribute("aria-selected") !== "true") fireEvent.click(option(`file-${index}.md`))
      })
      expect(box()).not.toBeNull()
      expect(within(list()!).getAllByRole("option")).toHaveLength(10)
      expect(within(list()!).queryAllByRole("option", { selected: true })).toHaveLength(count)
      expect(screen.getByText(countLine(count))).toBeInTheDocument()
      expect(chips()).toHaveLength(0)
      expect(screen.queryByLabelText("Chat context")).toBeNull()
    }
  })

  it("shows two rows of chips and a +N chip once the list closes, and +N opens the list", () => {
    withRowWidth(400)
    render(<Harness sources={TEN} />)
    pick(8)
    closeList()

    // Two rows of two capped chips, the last place taken by +5.
    expect(chips().map((chip) => chip.getAttribute("aria-label"))).toEqual([
      "Remove file-0.md",
      "Remove file-1.md",
      "Remove file-2.md",
    ])
    expect(screen.getByText("file-0.md").closest("span[class*='max-w-48']")).not.toBeNull()
    const more = screen.getByRole("button", { name: "Show 5 more attached files" })
    expect(more).toHaveTextContent("+5")
    fireEvent.click(more)
    // "+N" leaves the screen on open; focus goes into the list, not to the page.
    expect(list()).toHaveFocus()
    expect(chips()).toHaveLength(0)
    expect(screen.getByText(countLine(8))).toBeInTheDocument()
  })

  it("names the +N chip for a screen reader, one file in the singular", () => {
    render(
      <>
        <MoreFilesChip count={1} onOpen={vi.fn()} />
        <MoreFilesChip count={5} onOpen={vi.fn()} />
      </>,
    )
    expect(screen.getByRole("button", { name: "Show 1 more attached file" })).toHaveTextContent("+1")
    expect(screen.getByRole("button", { name: "Show 5 more attached files" })).toHaveTextContent("+5")
  })

  it("shows every chip with no +N when they fit in two rows", () => {
    withRowWidth(400)
    render(<Harness sources={TEN} />)
    pick(4)
    closeList()
    expect(chips()).toHaveLength(4)
    expect(screen.queryByRole("button", { name: /^Show \d+ more attached/ })).toBeNull()
  })

  it("drops an unchecked file and a removed chip from the chips and the count", () => {
    withRowWidth(400)
    render(<Harness sources={TEN} />)
    pick(8)
    fireEvent.click(option("file-0.md"))
    expect(screen.getByText(countLine(7))).toBeInTheDocument()
    closeList()
    expect(chips()[0]).toHaveAttribute("aria-label", "Remove file-1.md")
    expect(screen.getByRole("button", { name: "Show 4 more attached files" })).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Remove file-1.md" }))
    expect(chips()[0]).toHaveAttribute("aria-label", "Remove file-2.md")
    expect(screen.getByRole("button", { name: "Show 3 more attached files" })).toBeInTheDocument()
    openList()
    expect(screen.getByText(countLine(6))).toBeInTheDocument()
    expect(option("file-1.md")).toHaveAttribute("aria-selected", "false")
  })
})
