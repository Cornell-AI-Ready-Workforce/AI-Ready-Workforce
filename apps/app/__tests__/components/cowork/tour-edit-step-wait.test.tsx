/**
 * The tour's edit step while it holds Next (L773): a second line says what
 * releases it, and a press in the popup keeps the caret in the file, so the
 * candidate's next keys still reach it. The first edit removes the line and
 * releases Next as before. The open step leads into it by itself once the file
 * is open (L775), by pointer or keyboard alike.
 */

import { useState, type ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { CoworkTour, type CoworkTourHandle } from "@/components/candidate/cowork/cowork-tour"
import { OUTPUT_FOCUS_BODY_END } from "@/components/candidate/cowork/output-body"

const FILE_ROW_ID = "workspace-artifact-art-review"
const ANCHORS = ["cowork-tour-task", "cowork-tour-files", FILE_ROW_ID, "cowork-tour-composer", "cowork-tour-resize", "cowork-tour-deliverables"]
const OPEN_STEP = "Click Review to open it."
const EDIT_STEP = "You can make changes manually too! Try typing something."
const WAIT_LINE = "Type in the file to continue."
const BODY = "Existing body."

const tourHandle: { current: CoworkTourHandle | null } = { current: null }

// The workspace's half of the do-it steps: the Files row whose click it routes
// to the tour, the open file under the preview anchor, and the draft's dirty
// flag that its typing raises.
function Harness({ file, outputAvailable = true }: { file: (markDirty: () => void) => ReactNode; outputAvailable?: boolean }) {
  const [draftDirty, setDraftDirty] = useState(false)
  return (
    <>
      {ANCHORS.map((id) =>
        id === FILE_ROW_ID ? <button key={id} id={id} type="button" onClick={() => tourHandle.current?.openFile()}>Open Review</button> : <div key={id} id={id} />,
      )}
      <div id="cowork-tour-preview">{file(() => setDraftDirty(true))}</div>
      <CoworkTour
        ref={tourHandle}
        seenKey="aiw:cowork-tour-seen:session-wait"
        fileRowId={FILE_ROW_ID}
        fileName="Review"
        draftDirty={draftDirty}
        outputAvailable={outputAvailable}
        onPrepareFile={vi.fn().mockResolvedValue(true)}
      />
    </>
  )
}

function textEditor(markDirty: () => void) {
  return <textarea aria-label="Output body" data-output-body defaultValue={BODY} onChange={markDirty} />
}

function popup() {
  return screen.getByRole("dialog", { name: "Workspace tour" })
}

function next() {
  return within(popup()).getByRole("button", { name: "Next" })
}

// The open step takes the keyboard to its row two animation frames after it
// shows. A busy machine delays frames, so the tests wait on the focus itself.
async function rowFocused() {
  await waitFor(() => expect(screen.getByRole("button", { name: "Open Review" })).toHaveFocus())
}

// Frames run in the order they were asked for, so once a frame asked for now
// has run, every frame the tour was already waiting on has run too.
async function pendingFramesRun() {
  await act(async () => {
    await new Promise((resolve) => requestAnimationFrame(resolve))
  })
}

// Steps 1 and 2 by Next, the open step by the row click alone. The tour moves
// on after the open and one animation frame.
async function goToEditStep() {
  fireEvent.click(next())
  fireEvent.click(next())
  act(() => tourHandle.current!.openFile())
  expect(await screen.findByText(EDIT_STEP)).toBeInTheDocument()
}

afterEach(() => {
  cleanup()
  window.localStorage.clear()
})

describe("CoworkTour edit step while Next is held", () => {
  it("shows the wait line under the step text until the first edit, and not before or after the step", async () => {
    render(<Harness file={textEditor} />)
    expect(screen.queryByText(WAIT_LINE)).toBeNull()
    await goToEditStep()

    const stepText = screen.getByText(EDIT_STEP)
    const waitLine = screen.getByText(WAIT_LINE)
    expect(stepText.compareDocumentPosition(waitLine) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(next()).toBeDisabled()

    fireEvent.change(screen.getByRole("textbox", { name: "Output body" }), { target: { value: BODY + " Mine." } })
    expect(screen.queryByText(WAIT_LINE)).toBeNull()
    expect(screen.getByText(EDIT_STEP)).toBeInTheDocument()
    expect(next()).toBeEnabled()

    fireEvent.click(next())
    expect(screen.queryByText(EDIT_STEP)).toBeNull()
    expect(screen.queryByText(WAIT_LINE)).toBeNull()
  })

  it("keeps the caret at the end of the text editor when the popup or the held Next is pressed", async () => {
    render(<Harness file={textEditor} />)
    await goToEditStep()
    const editor = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Output body" })

    for (const target of [next(), screen.getByText(EDIT_STEP), screen.getByText(WAIT_LINE)]) {
      editor.setSelectionRange(0, 0)
      editor.blur()
      // fireEvent returns false when a handler prevented the press's default,
      // which is the focus move to the popup.
      expect(fireEvent.mouseDown(target)).toBe(false)
      expect(editor).toHaveFocus()
      expect([editor.selectionStart, editor.selectionEnd]).toEqual([BODY.length, BODY.length])
    }
  })

  it("asks an output page for the caret at its body end when the popup is pressed", async () => {
    const focusEnd = vi.fn()
    render(<Harness file={() => <div data-output-editable ref={(page) => page?.addEventListener(OUTPUT_FOCUS_BODY_END, focusEnd)} />} />)
    await goToEditStep()
    const before = focusEnd.mock.calls.length

    expect(fireEvent.mouseDown(next())).toBe(false)
    expect(focusEnd).toHaveBeenCalledTimes(before + 1)
  })

  it("leaves a press in the popup alone once the candidate has edited", async () => {
    render(<Harness file={textEditor} />)
    await goToEditStep()
    fireEvent.change(screen.getByRole("textbox", { name: "Output body" }), { target: { value: BODY + " Mine." } })

    expect(fireEvent.mouseDown(screen.getByText(EDIT_STEP))).toBe(true)
    expect(fireEvent.mouseDown(next())).toBe(true)
  })
})

describe("CoworkTour open step (L775)", () => {
  it("moves on to the edit step once the file is open, with no Next on the way", async () => {
    render(<Harness file={textEditor} />)
    fireEvent.click(next())
    fireEvent.click(next())
    await rowFocused()
    expect(screen.getByText(OPEN_STEP)).toBeInTheDocument()

    // Every state the popup passes through between the two steps.
    const states: { text: string; buttons: string[] }[] = []
    const observer = new MutationObserver(() => {
      const dialog = screen.queryByRole("dialog", { name: "Workspace tour" })
      if (dialog) states.push({ text: dialog.textContent ?? "", buttons: within(dialog).queryAllByRole("button").map((button) => button.textContent ?? "") })
    })
    observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true })
    act(() => tourHandle.current!.openFile())
    expect(await screen.findByText(EDIT_STEP)).toBeInTheDocument()
    observer.disconnect()

    expect(screen.getByText("4 of 7")).toBeInTheDocument()
    expect(states.length).toBeGreaterThan(0)
    expect(states.every((state) => state.text.includes(OPEN_STEP) || state.text.includes(EDIT_STEP))).toBe(true)
    expect(states.filter((state) => state.text.includes(OPEN_STEP)).every((state) => state.buttons.length === 0)).toBe(true)

    // The arrival is the one Next used to make: caret at the body end, the
    // wait line, and Next held.
    const editor = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Output body" })
    expect(editor).toHaveFocus()
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([BODY.length, BODY.length])
    expect(screen.getByText(WAIT_LINE)).toBeInTheDocument()
    expect(next()).toBeDisabled()
  })

  it.each([["Enter", "{Enter}"], ["Space", " "]])("moves on the same way when %s opens the row, with the keyboard in the file", async (_key, keys) => {
    const user = userEvent.setup()
    render(<Harness file={textEditor} />)
    fireEvent.click(next())
    fireEvent.click(next())
    await rowFocused()
    await user.keyboard(keys)

    expect(await screen.findByText(EDIT_STEP)).toBeInTheDocument()
    const editor = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Output body" })
    expect(editor).toHaveFocus()
    await user.keyboard("!")
    expect(editor).toHaveValue(BODY + "!")
    expect(next()).toBeEnabled()
  })

  it("keeps the keyboard in the file when the row opens before the step has moved the keyboard to it", async () => {
    render(<Harness file={textEditor} />)
    fireEvent.click(next())
    fireEvent.click(next())
    // The open lands in the two frames the step waits before it focuses the row.
    act(() => tourHandle.current!.openFile())
    expect(await screen.findByText(EDIT_STEP)).toBeInTheDocument()
    // The row's second frame was asked for before the edit step arrived, so it
    // has run here: a move to the row would have taken the keyboard by now.
    await pendingFramesRun()
    expect(screen.getByRole("textbox", { name: "Output body" })).toHaveFocus()
  })

  it("waits on Next after the open when there is no edit step to move on to", async () => {
    // No direct edit: the step after the open is the composer step, which
    // would close the file the candidate just opened.
    render(<Harness file={textEditor} outputAvailable={false} />)
    fireEvent.click(next())
    fireEvent.click(next())
    await rowFocused()
    act(() => tourHandle.current!.openFile())
    // Next takes the keyboard once the open has landed.
    await waitFor(() => expect(next()).toHaveFocus())

    expect(screen.getByText(OPEN_STEP)).toBeInTheDocument()
    expect(screen.getByText("3 of 6")).toBeInTheDocument()
    expect(next()).toBeEnabled()
    expect(next()).toHaveFocus()
    fireEvent.click(next())
    expect(screen.getByText("4 of 6")).toBeInTheDocument()
  })
})
