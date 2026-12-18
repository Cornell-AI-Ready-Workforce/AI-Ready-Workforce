/**
 * The open step moves on once the open reports the file ready, but the opened
 * file can still be a render away from the screen. The tour waits for the edit
 * step's anchor, checking once per frame, and shows Retry only when the anchor
 * has not appeared within ANCHOR_WAIT_MS (L775).
 */

import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"

import { CoworkTour, type CoworkTourHandle } from "@/components/candidate/cowork/cowork-tour"
import { ANCHOR_WAIT_MS } from "@/components/candidate/cowork/tour-steps"

const FILE_ROW_ID = "workspace-artifact-art-review"
const ANCHORS = ["cowork-tour-task", "cowork-tour-files", FILE_ROW_ID, "cowork-tour-composer", "cowork-tour-resize", "cowork-tour-deliverables"]
const EDIT_STEP = "You can make changes manually too! Try typing something."
const BODY = "Existing body."

const tourHandle: { current: CoworkTourHandle | null } = { current: null }

// The workspace's half of the open: the row routes its click to the tour, and
// the opened file's pane, which holds the edit step's anchor, renders only
// when the test says the render has happened.
function Harness({ shown }: { shown: boolean }) {
  return (
    <>
      {ANCHORS.map((id) =>
        id === FILE_ROW_ID ? <button key={id} id={id} type="button" onClick={() => tourHandle.current?.openFile()}>Open Review</button> : <div key={id} id={id} />,
      )}
      {shown && (
        <div id="cowork-tour-preview">
          <textarea aria-label="Output body" data-output-body defaultValue={BODY} />
        </div>
      )}
      <CoworkTour
        ref={tourHandle}
        seenKey="aiw:cowork-tour-seen:session-anchor"
        fileRowId={FILE_ROW_ID}
        fileName="Review"
        draftDirty={false}
        outputAvailable
        onPrepareFile={vi.fn().mockResolvedValue(true)}
      />
    </>
  )
}

function popup() {
  return screen.getByRole("dialog", { name: "Workspace tour" })
}

// Frames from here on run only when the test runs them, at the time it gives.
function holdFrames() {
  const held: FrameRequestCallback[] = []
  vi.spyOn(window, "requestAnimationFrame").mockImplementation((callback) => held.push(callback))
  return async (time: number) => {
    await act(async () => {
      for (const callback of held.splice(0)) callback(time)
    })
  }
}

// The open step on screen with its row focused, then the row's open, which
// reports the file ready while the frames are held.
async function openWithHeldFrames() {
  const { rerender } = render(<Harness shown={false} />)
  fireEvent.click(within(popup()).getByRole("button", { name: "Next" }))
  fireEvent.click(within(popup()).getByRole("button", { name: "Next" }))
  await waitFor(() => expect(screen.getByRole("button", { name: "Open Review" })).toHaveFocus())
  const runFrame = holdFrames()
  await act(async () => {
    tourHandle.current!.openFile()
  })
  return { runFrame, showFile: () => rerender(<Harness shown />) }
}

function expectStillOpening() {
  expect(screen.queryByRole("alert")).toBeNull()
  expect(screen.getByRole("status")).toHaveTextContent("Opening file")
  expect(screen.getByText("3 of 7")).toBeInTheDocument()
}

afterEach(() => {
  vi.restoreAllMocks()
  cleanup()
  window.localStorage.clear()
})

describe("CoworkTour edit step anchor wait (L775)", () => {
  it("moves on once the opened file renders frames after the open, with no Retry on the way", async () => {
    const { runFrame, showFile } = await openWithHeldFrames()

    for (const time of [0, 16, 33]) {
      await runFrame(time)
      expectStillOpening()
    }

    showFile()
    await runFrame(50)

    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByText("4 of 7")).toBeInTheDocument()
    expect(screen.getByText(EDIT_STEP)).toBeInTheDocument()
    const editor = screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Output body" })
    expect(editor).toHaveFocus()
    expect([editor.selectionStart, editor.selectionEnd]).toEqual([BODY.length, BODY.length])
  })

  it("shows Retry once the anchor has not appeared within the wait", async () => {
    const { runFrame } = await openWithHeldFrames()

    await runFrame(0)
    await runFrame(ANCHOR_WAIT_MS - 1)
    expectStillOpening()

    await runFrame(ANCHOR_WAIT_MS)
    expect(screen.getByRole("alert")).toHaveTextContent("could not be opened")
    expect(within(popup()).getByRole("button", { name: "Retry" })).toBeInTheDocument()
    expect(screen.getByText("3 of 7")).toBeInTheDocument()
  })
})
