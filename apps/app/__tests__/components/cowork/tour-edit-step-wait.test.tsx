/**
 * The tour's edit step while it holds Next (L773): a second line says what
 * releases it, and a press in the popup keeps the caret in the file, so the
 * candidate's next keys still reach it. The first edit removes the line and
 * releases Next as before.
 */

import { useState, type ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"

import { CoworkTour, type CoworkTourHandle } from "@/components/candidate/cowork/cowork-tour"
import { OUTPUT_FOCUS_BODY_END } from "@/components/candidate/cowork/output-body"

const FILE_ROW_ID = "workspace-artifact-art-review"
const ANCHORS = ["cowork-tour-task", "cowork-tour-files", FILE_ROW_ID, "cowork-tour-composer", "cowork-tour-resize", "cowork-tour-deliverables"]
const EDIT_STEP = "You can make changes manually too! Try typing something."
const WAIT_LINE = "Type in the file to continue."
const BODY = "Existing body."

const tourHandle: { current: CoworkTourHandle | null } = { current: null }

// The workspace's half of the edit step: the open file under the preview anchor,
// and the draft's dirty flag that its typing raises.
function Harness({ file }: { file: (markDirty: () => void) => ReactNode }) {
  const [draftDirty, setDraftDirty] = useState(false)
  return (
    <>
      {ANCHORS.map((id) => <div key={id} id={id} />)}
      <div id="cowork-tour-preview">{file(() => setDraftDirty(true))}</div>
      <CoworkTour
        ref={tourHandle}
        seenKey="aiw:cowork-tour-seen:session-wait"
        fileRowId={FILE_ROW_ID}
        fileName="Review"
        draftDirty={draftDirty}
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

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 40))
  })
}

// Steps 1 and 2 by Next, the open step by the row click and Next.
async function goToEditStep() {
  fireEvent.click(next())
  fireEvent.click(next())
  act(() => tourHandle.current!.openFile())
  await settle()
  fireEvent.click(next())
  await settle()
  expect(screen.getByText(EDIT_STEP)).toBeInTheDocument()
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
