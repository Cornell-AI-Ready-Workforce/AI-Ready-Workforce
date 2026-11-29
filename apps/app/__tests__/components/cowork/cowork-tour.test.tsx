/**
 * Attempt-1 onboarding tour (owner findings 2026-08-24): shown once at the start
 * of attempt 1, skippable at every step, suppressed by a localStorage seen-flag,
 * and never rendered when the caller withholds the seen-key (attempt 2).
 * A spotlight backdrop dims everything but the anchored element, absorbs outside
 * presses so a stray click can never end the tour, and Escape still skips it.
 */

import { useState, type ComponentProps } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { COMPOSER_STEP_TEXT, CoworkTour, type CoworkTourHandle } from "@/components/candidate/cowork/cowork-tour"

const SEEN_KEY = "aiw:cowork-tour-seen:session-x"
const FILE_ROW_ID = "workspace-artifact-art-email"
const FILE_NAME = "Follow-up email to Dana"

// Distinct rects per anchor so the spotlight cut-out and the popover's registered
// anchor are both attributable to exactly one step.
const TARGET_RECTS = {
  "cowork-tour-task": { x: 0, y: 40, width: 230, height: 240 },
  "cowork-tour-files": { x: 900, y: 40, width: 260, height: 300 },
  // The demonstrated output's row in the Files panel — the do-it anchor of step 3.
  [FILE_ROW_ID]: { x: 900, y: 360, width: 240, height: 40 },
  "cowork-tour-preview": { x: 620, y: 40, width: 270, height: 300 },
  "cowork-tour-composer": { x: 260, y: 620, width: 340, height: 80 },
  "cowork-tour-resize": { x: 240, y: 40, width: 8, height: 660 },
  // One anchor over the Deliverables list and the Submit footer together.
  "cowork-tour-deliverables": { x: 0, y: 300, width: 230, height: 200 },
} as const

const TARGET_IDS = Object.keys(TARGET_RECTS) as (keyof typeof TARGET_RECTS)[]

type Box = { x: number; y: number; width: number; height: number }

// Lets a test move an anchor mid-tour, the way a viewport resize would.
const resized = new Map<string, Box>()

function measure(id: keyof typeof TARGET_RECTS) {
  const { x, y, width, height } = resized.get(id) ?? TARGET_RECTS[id]
  return { x, y, width, height, top: y, left: x, right: x + width, bottom: y + height, toJSON: () => ({}) } as DOMRect
}

// `inside` puts real controls within a target, the way the deliverables anchor
// holds its slots and the Submit button.
function withTargets(node: React.ReactNode, omit: readonly string[] = [], inside: Partial<Record<string, React.ReactNode>> = {}) {
  return (
    <>
      {TARGET_IDS.filter((id) => !omit.includes(id)).map((id) => (
        <div
          key={id}
          id={id}
          ref={(element) => {
            if (element) element.getBoundingClientRect = () => measure(id)
          }}
        >
          {inside[id]}
        </div>
      ))}
      {/* A real workspace control, to prove the tour keeps the keyboard away from it. */}
      <button type="button" id="workspace-control">Submit work</button>
      {node}
    </>
  )
}

function spotlight() {
  const cutout = document.querySelector<HTMLElement>("[data-cowork-tour-spotlight]")
  if (!cutout) throw new Error("spotlight cut-out not rendered")
  const { left, top, width, height } = cutout.style
  return { left, top, width, height }
}

function ring() {
  const edge = document.querySelector<HTMLElement>("[data-cowork-tour-ring]")
  if (!edge) throw new Error("spotlight ring not rendered")
  const { left, top, width, height } = edge.style
  return { left, top, width, height }
}

// The cut-out is the anchor rect plus an 8px halo, where the neighbours leave
// room for one and the viewport has room to show it.
function haloed(id: keyof typeof TARGET_RECTS) {
  const { x, y, width, height } = resized.get(id) ?? TARGET_RECTS[id]
  const left = Math.max(0, x - 8)
  const top = Math.max(0, y - 8)
  const right = Math.min(window.innerWidth, x + width + 8)
  const bottom = Math.min(window.innerHeight, y + height + 8)
  return { left: `${left}px`, top: `${top}px`, width: `${right - left}px`, height: `${bottom - top}px` }
}

// A control the tour does not anchor on, placed by the test to crowd an anchor,
// or, marked as the composer's +, for the composer step to ring.
function neighbour(box: Box, attach = false) {
  return (
    <button
      type="button"
      data-cowork-tour-attach={attach || undefined}
      ref={(element) => {
        if (element) element.getBoundingClientRect = () => ({
          ...box,
          top: box.y,
          left: box.x,
          right: box.x + box.width,
          bottom: box.y + box.height,
          toJSON: () => ({}),
        }) as DOMRect
      }}
    >
      Neighbour
    </button>
  )
}

function popup() {
  return screen.getByRole("dialog", { name: "Workspace tour" })
}

// The step's own control, whatever it currently reads: Next, Done or Retry. The
// open step has none until its file is open, so asking for one there is a test
// error, not a Skip.
function primaryControl() {
  const buttons = within(popup()).getAllByRole("button")
  if (buttons.length < 2) throw new Error("this step has no control of its own")
  return buttons[buttons.length - 1]
}

function clickPrimary() {
  fireEvent.click(primaryControl())
}

function shields() {
  return [...document.querySelectorAll<HTMLElement>("[data-cowork-tour-shield]")]
}

// The tour's handle, as the workspace holds it: the spotlighted Files row's
// click is routed straight back into the tour through it.
const tourHandle: { current: CoworkTourHandle | null } = { current: null }

/**
 * The workspace's half of the two do-it steps: it holds the handle the file
 * row's click runs, and owns the output draft's dirty flag, which the editor
 * raises the moment the candidate types — what releases the edit step's Next.
 */
function TourHarness({
  omit = [],
  inside,
  ...props
}: Partial<ComponentProps<typeof CoworkTour>> & { omit?: readonly string[]; inside?: Partial<Record<string, React.ReactNode>> }) {
  const [draftDirty, setDraftDirty] = useState(false)
  return (
    <>
      {withTargets(
        <CoworkTour
          ref={tourHandle}
          seenKey={SEEN_KEY}
          fileRowId={FILE_ROW_ID}
          fileName={FILE_NAME}
          draftDirty={draftDirty}
          {...props}
        />,
        omit,
        inside,
      )}
      {/* Stands in for the output editor the edit step spotlights. */}
      <textarea aria-label="Work editor" onChange={() => setDraftDirty(true)} />
    </>
  )
}

function renderTour(props: Partial<ComponentProps<typeof CoworkTour>> & { omit?: readonly string[]; inside?: Partial<Record<string, React.ReactNode>> } = {}) {
  return render(<TourHarness {...props} />)
}

/**
 * jsdom ships no IntersectionObserver, so the tour's layout-shift watch has to
 * be stood up and driven by hand. Base UI's positioner watches layout shift the
 * same way and builds its own observer once the stub exists; its options carry a
 * `root` where the tour's do not, which is how `ours` tells them apart.
 */
function stubIntersectionObserver() {
  const built: { callback: IntersectionObserverCallback; options?: IntersectionObserverInit }[] = []
  class FakeIntersectionObserver {
    constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
      built.push({ callback, options })
    }
    observe() {}
    unobserve() {}
    disconnect() {}
    takeRecords(): IntersectionObserverEntry[] {
      return []
    }
  }
  vi.stubGlobal("IntersectionObserver", FakeIntersectionObserver)

  const ours = () => built.filter((entry) => entry.options?.root === undefined)
  const fire = (ratio: number) => {
    const latest = ours()[ours().length - 1]
    act(() => {
      latest.callback([{ intersectionRatio: ratio } as IntersectionObserverEntry], {} as IntersectionObserver)
    })
  }
  return { ours, fire }
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  window.localStorage.clear()
  resized.clear()
})

// Fakes only the timers a step could move on by itself with, and the tour's own
// rAF. Leaving Date and intervals on the wall clock keeps Base UI working as it
// does everywhere else in this file.
function fakeStepTimers() {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout", "requestAnimationFrame", "cancelAnimationFrame"] })
}

// The workspace's row click, routed back into the tour: the open step has no
// control of its own until its file is open.
function openFileRow() {
  act(() => tourHandle.current!.openFile())
}

// The candidate's own typing in the output, which releases the edit step's Next.
function typeInEditor() {
  fireEvent.change(screen.getByRole("textbox", { name: "Work editor" }), { target: { value: "My own line." } })
}

// Everything the row click queues: the open itself, and the commit that takes
// the "Opening file…" status off and brings the step's Next in.
async function settleFileOpen() {
  await act(async () => {
    if (vi.isFakeTimers()) await vi.advanceTimersByTimeAsync(0)
    else await new Promise((resolve) => setTimeout(resolve, 0))
  })
}

// Next on the open step prepares the edit step: the opener and the tour's own
// animation frame both run before the step changes.
async function settleAdvance() {
  await act(async () => {
    if (vi.isFakeTimers()) await vi.runAllTimersAsync()
    else await new Promise((resolve) => setTimeout(resolve, 40))
  })
}

beforeEach(() => {
  window.localStorage.clear()
  resized.clear()
})

// Walks to a zero-based step index the way a candidate does: the open step is
// left by opening the file from its row and then pressing Next, the edit step by
// typing in the output and then pressing Next.
async function goToStep(target: number) {
  for (let index = 0; index < target; index += 1) {
    if (index === 2) {
      openFileRow()
      await settleFileOpen()
      clickPrimary()
      await settleAdvance()
      continue
    }
    if (index === 3) typeInEditor()
    clickPrimary()
  }
}

describe("CoworkTour", () => {
  it("waits on the candidate to open the file, then on Next, then prepares the edit step", async () => {
    const prepare = vi.fn().mockResolvedValue(true)
    renderTour({ onPrepareFile: prepare, linkingRequired: false })
    await goToStep(2)

    // The open step anchors the file's own row, opens nothing on its own, and
    // carries no control: Skip apart, the row click is the only way forward.
    expect(screen.getByText(`Click ${FILE_NAME} to open it.`)).toBeInTheDocument()
    expect(spotlight()).toEqual(haloed(FILE_ROW_ID))
    expect(prepare).not.toHaveBeenCalled()
    expect(within(popup()).getAllByRole("button").map((button) => button.textContent)).toEqual(["Skip tour"])

    openFileRow()
    expect(screen.getByRole("status")).toHaveTextContent("Opening file")
    await settleFileOpen()

    // Open, the file stays on screen with the step: Next appears and takes the
    // keyboard, and nothing moves until the candidate presses it.
    expect(prepare).toHaveBeenCalledOnce()
    expect(screen.queryByRole("status")).toBeNull()
    expect(screen.getByText("3 of 7")).toBeInTheDocument()
    expect(primaryControl()).toHaveTextContent("Next")
    expect(primaryControl()).toHaveFocus()

    clickPrimary()
    await settleAdvance()
    expect(screen.getByText("You can make changes manually too! Try typing something.")).toBeInTheDocument()
    // The edit step asks for the same file again, which the workspace keeps open.
    expect(prepare).toHaveBeenCalledTimes(2)
    expect(spotlight()).toEqual(haloed("cowork-tour-preview"))

    // Next is there from the start but held until the candidate has typed.
    expect(primaryControl()).toHaveTextContent("Next")
    expect(primaryControl()).toBeDisabled()
    typeInEditor()
    expect(primaryControl()).toBeEnabled()

    for (let index = 0; index < 3; index++) clickPrimary()
    expect(screen.getByText("Your deliverables are listed here. Submit before the timer runs out.")).toBeInTheDocument()
  })

  it("keeps the opened file on screen however long the candidate takes", async () => {
    fakeStepTimers()
    const prepare = vi.fn().mockResolvedValue(true)
    renderTour({ onPrepareFile: prepare })
    await goToStep(2)
    openFileRow()
    await settleFileOpen()

    // No timer moves the step on: a candidate reading the file for a minute is
    // still on it, with the file it opened and its Next.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(60_000)
    })
    expect(prepare).toHaveBeenCalledOnce()
    expect(screen.getByText("3 of 7")).toBeInTheDocument()
    expect(screen.getByText(`Click ${FILE_NAME} to open it.`)).toBeInTheDocument()
    expect(primaryControl()).toHaveTextContent("Next")
  })

  it("keeps the current step on a failed file load and permits retry", async () => {
    const prepare = vi.fn().mockResolvedValueOnce(false).mockResolvedValue(true)
    renderTour({ onPrepareFile: prepare })
    await goToStep(2)
    openFileRow()
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be opened")
    expect(screen.getByText("3 of 7")).toBeInTheDocument()
    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await settleFileOpen()
    // The retried open lands like a first one: on the same step, now with Next.
    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByText("3 of 7")).toBeInTheDocument()
    expect(primaryControl()).toHaveTextContent("Next")
  })

  it("does not reopen a tour dismissed while its file is loading", async () => {
    let finish!: (result: boolean) => void
    const prepare = () => new Promise<boolean>((resolve) => { finish = resolve })
    renderTour({ onPrepareFile: prepare })
    await goToStep(2)
    openFileRow()
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    await act(async () => { finish(true); await new Promise((resolve) => setTimeout(resolve, 40)) })
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
  })

  it("lets the pointer through to the anchor on do-it steps only", async () => {
    const user = userEvent.setup()
    renderTour({ onPrepareFile: vi.fn().mockResolvedValue(true) })

    // Pointer step: the dim itself absorbs presses and the workspace behind it is
    // hidden from assistive tech, so no shield is needed.
    const backdrop = () => document.querySelector<HTMLElement>('[data-slot="popover-backdrop"]')!
    expect(backdrop().classList).not.toContain("pointer-events-none")
    expect(shields()).toHaveLength(0)
    expect(screen.queryByRole("button", { name: "Submit work" })).toBeNull()

    await goToStep(2)

    // Do-it step: the dim stops swallowing presses, four shields cover everything
    // but the spotlight, and the workspace is reachable again.
    expect(backdrop().classList).toContain("pointer-events-none")
    expect(shields().map((shield) => shield.dataset.coworkTourShield)).toEqual(["top", "bottom", "left", "right"])
    expect(screen.getByRole("button", { name: "Submit work" })).toBeInTheDocument()

    // A press on a shield is swallowed rather than ending or advancing the tour.
    await user.click(shields()[0])
    expect(screen.getByText("3 of 7")).toBeInTheDocument()

    // Back on a pointer step the shields go away with the pass-through.
    openFileRow()
    await settleFileOpen()
    clickPrimary()
    await settleAdvance()
    typeInEditor()
    clickPrimary()
    expect(shields()).toHaveLength(0)
    expect(backdrop().classList).not.toContain("pointer-events-none")
  })

  it("still ends on Escape from a do-it step", async () => {
    const user = userEvent.setup()
    const onTerminate = vi.fn()
    renderTour({ onTerminate })
    await goToStep(2)
    expect(screen.getByText(`Click ${FILE_NAME} to open it.`)).toBeInTheDocument()

    await user.keyboard("{Escape}")

    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(onTerminate).toHaveBeenCalledWith("escaped")
  })

  it("reports the active do-it step so the workspace can route the row click and the draft", async () => {
    const onDoItStep = vi.fn()
    const prepare = vi.fn().mockResolvedValue(true)
    const { unmount } = renderTour({ onDoItStep, onPrepareFile: prepare })

    expect(onDoItStep).toHaveBeenLastCalledWith(null)
    await goToStep(2)
    expect(onDoItStep).toHaveBeenLastCalledWith("open-file")

    openFileRow()
    await settleFileOpen()
    expect(onDoItStep).toHaveBeenLastCalledWith("open-file")
    clickPrimary()
    await settleAdvance()
    expect(onDoItStep).toHaveBeenLastCalledWith("edit-output")

    // Leaving the step by unmount reports it too, so the demo draft is discarded
    // even when the workspace drops the tour mid-step.
    unmount()
    expect(onDoItStep).toHaveBeenLastCalledWith(null)
  })

  it("walks the steps, finishes on the last, and records the seen-flag", async () => {
    const onTerminate = vi.fn()
    renderTour({ onTerminate })

    expect(screen.getByText("Read the task and objective here.")).toBeInTheDocument()
    expect(screen.getByText("1 of 7")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Skip tour" })).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText("All the files you need are here.")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText(`Click ${FILE_NAME} to open it.`)).toBeInTheDocument()

    openFileRow()
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText("You can make changes manually too! Try typing something.")).toBeInTheDocument()

    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled()
    typeInEditor()
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText("Drag the dividers to resize any panel.")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText("Link a finished output to each deliverable, then Submit before the timer runs out.")).toBeInTheDocument()
    expect(screen.getByText("7 of 7")).toBeInTheDocument()

    // Last step finishes the tour and persists the seen-flag.
    fireEvent.click(screen.getByRole("button", { name: "Done" }))
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
    expect(onTerminate).toHaveBeenCalledOnce()
    expect(onTerminate).toHaveBeenCalledWith("completed")
  })

  // The edit step (index 3) among them: a candidate who never types can still leave by Skip.
  it.each([0, 3])("is skippable at step %i and records the seen-flag", async (targetStep) => {
    const onTerminate = vi.fn()
    renderTour({ onTerminate })

    await goToStep(targetStep)
    expect(screen.getByText(`${targetStep + 1} of 7`)).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
    expect(onTerminate).toHaveBeenCalledOnce()
    expect(onTerminate).toHaveBeenCalledWith("skipped")
  })

  it("clips the spotlight to the anchor's scrolling ancestor so overflow below the panel is not cut out", () => {
    // The task anchor is the content block inside a scrolling panel; its own box
    // runs 400px past the panel's visible bottom edge.
    render(
      <>
        {withTargets(<CoworkTour seenKey={SEEN_KEY} />, ["cowork-tour-task"])}
        <div
          style={{ overflowY: "auto" }}
          ref={(element) => {
            if (element)
              element.getBoundingClientRect = () =>
                ({ x: 0, y: 40, width: 230, height: 240, top: 40, left: 0, right: 230, bottom: 280, toJSON: () => ({}) }) as DOMRect
          }}
        >
          <div
            id="cowork-tour-task"
            ref={(element) => {
              if (element)
                element.getBoundingClientRect = () =>
                  ({ x: 0, y: 40, width: 230, height: 640, top: 40, left: 0, right: 230, bottom: 680, toJSON: () => ({}) }) as DOMRect
            }}
          />
        </div>
      </>,
    )

    expect(spotlight()).toEqual(haloed("cowork-tour-task"))
  })

  it("dims the workspace and cuts the spotlight out around the active step's anchor", async () => {
    renderTour()

    const backdrop = document.querySelector('[data-slot="popover-backdrop"]')
    expect(backdrop).not.toBeNull()
    expect(spotlight()).toEqual(haloed("cowork-tour-task"))
    // The lit edge is its own element on the dim's box, so it can never be
    // drawn outside the cut-out it marks.
    expect(ring()).toEqual(spotlight())

    // The cut-out follows the anchor as the tour advances, step for step.
    clickPrimary()
    expect(spotlight()).toEqual(haloed("cowork-tour-files"))

    clickPrimary()
    expect(spotlight()).toEqual(haloed(FILE_ROW_ID))

    // The lit row stays lit while its file is open, until Next.
    openFileRow()
    expect(spotlight()).toEqual(haloed(FILE_ROW_ID))
    clickPrimary()
    expect(spotlight()).toEqual(haloed("cowork-tour-preview"))

    typeInEditor()
    clickPrimary()
    expect(spotlight()).toEqual(haloed("cowork-tour-composer"))

    clickPrimary()
    expect(spotlight()).toEqual(haloed("cowork-tour-resize"))

    // The backdrop disappears with the tour.
    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
    expect(document.querySelector('[data-slot="popover-backdrop"]')).toBeNull()
  })

  it("stops the halo at a neighbour that sits inside it", () => {
    // Submit sits 4px under the deliverables list: an 8px halo on every side
    // would light the neighbour up and read as part of the step.
    render(withTargets(
      <>
        {neighbour({ x: 0, y: 284, width: 230, height: 40 })}
        <CoworkTour seenKey={SEEN_KEY} />
      </>,
    ))

    // The task anchor ends at y 280; the cut-out stops on the neighbour's top
    // edge and keeps the full halo on the other three sides.
    expect(spotlight()).toEqual({ left: "0px", top: "32px", width: "238px", height: "252px" })
  })

  it("keeps the ring on screen when the anchor sits against the window edges", () => {
    // Flush against the left and bottom edges: an unclamped halo would put the
    // cut-out at x -8 and past the window's bottom, and the inset ring would
    // lose both of those sides.
    resized.set("cowork-tour-task", { x: 0, y: window.innerHeight - 148, width: 230, height: 148 })
    render(withTargets(<CoworkTour seenKey={SEEN_KEY} />))

    expect(ring()).toEqual({
      left: "0px",
      top: `${window.innerHeight - 156}px`,
      width: "238px",
      height: "156px",
    })
  })

  it("ends on one step covering the deliverables and Submit together", async () => {
    renderTour()

    // The last step, on the anchor that wraps both.
    await goToStep(6)
    expect(screen.getByText("Link a finished output to each deliverable, then Submit before the timer runs out.")).toBeInTheDocument()
    expect(screen.getByText("7 of 7")).toBeInTheDocument()
    expect(spotlight()).toEqual(haloed("cowork-tour-deliverables"))
    expect(primaryControl()).toHaveTextContent("Done")
  })

  it("ignores the anchor's own controls when sizing its halo", async () => {
    // The merged step's anchor holds the deliverable slots and Submit, all
    // buttons. Here one of them runs past the anchor's measured box — which is
    // what a clipped panel does to the Submit footer — and counted as a
    // neighbour it would eat that side's halo.
    renderTour({ inside: { "cowork-tour-deliverables": neighbour({ x: 0, y: 495, width: 230, height: 40 }) } })

    await goToStep(6)
    expect(spotlight()).toEqual(haloed("cowork-tour-deliverables"))
  })

  it("anchors each step's popover to that step's own element", async () => {
    renderTour()

    // Base UI publishes the registered anchor's measured box on the positioner,
    // so this pins the popover to the step's element rather than to whichever
    // element the first step happened to resolve.
    const positioner = () => document.querySelector('[data-slot="popover-content"]')?.parentElement
    await waitFor(() => {
      expect(positioner()?.style.getPropertyValue("--anchor-width")).toBe("230px")
    })

    clickPrimary()
    await waitFor(() => {
      expect(positioner()?.style.getPropertyValue("--anchor-width")).toBe("260px")
    })

    // The open step hangs off the file's own row, not the preview pane.
    clickPrimary()
    await waitFor(() => {
      expect(positioner()?.style.getPropertyValue("--anchor-width")).toBe("240px")
    })

    openFileRow()
    clickPrimary()
    expect(screen.getByText("You can make changes manually too! Try typing something.")).toBeInTheDocument()
    await waitFor(() => {
      expect(positioner()?.style.getPropertyValue("--anchor-width")).toBe("270px")
    })

    typeInEditor()
    clickPrimary()
    expect(screen.getByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()
    await waitFor(() => {
      expect(positioner()?.style.getPropertyValue("--anchor-width")).toBe("340px")
      expect(positioner()?.style.getPropertyValue("--anchor-height")).toBe("80px")
    })
  })

  it("lights the composer and rings its + on the composer step only", async () => {
    renderTour({ inside: { "cowork-tour-composer": neighbour({ x: 270, y: 640, width: 36, height: 36 }, true) } })
    const controlRing = () => document.querySelector<HTMLElement>("[data-cowork-tour-control-ring]")
    expect(controlRing()).toBeNull()

    await goToStep(4)
    expect(screen.getByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()
    expect(screen.getByText("5 of 7")).toBeInTheDocument()
    expect(spotlight()).toEqual(haloed("cowork-tour-composer"))
    // 2 px off the + on each side.
    const { left, top, width, height } = controlRing()!.style
    expect({ left, top, width, height }).toEqual({ left: "268px", top: "638px", width: "40px", height: "40px" })

    clickPrimary()
    expect(controlRing()).toBeNull()
  })

  it("ignores clicks outside the popover instead of ending the tour", async () => {
    const user = userEvent.setup()
    renderTour()

    clickPrimary()
    expect(screen.getByText("All the files you need are here.")).toBeInTheDocument()

    const backdrop = document.querySelector('[data-slot="popover-backdrop"]')!
    await user.click(backdrop)
    await user.click(document.getElementById("cowork-tour-deliverables")!)

    // Still on the same step and still open — an outside press neither advances
    // nor ends the tour. The seen-flag was recorded when the tour first appeared
    // (once per browser), so the press leaves it standing rather than toggling it.
    expect(screen.getByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(screen.getByText("All the files you need are here.")).toBeInTheDocument()
    expect(screen.getByText("2 of 7")).toBeInTheDocument()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
  })

  it("skips a step whose anchor is absent and stays keyboard-navigable", async () => {
    const user = userEvent.setup()
    renderTour({ omit: [FILE_ROW_ID, "cowork-tour-preview"] })

    // Seven steps minus the two whose anchors are absent.
    expect(screen.getByText("Read the task and objective here.")).toBeInTheDocument()
    expect(screen.getByText("1 of 5")).toBeInTheDocument()

    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText("All the files you need are here.")).toBeInTheDocument()

    // Advancing skips both absent file steps straight to the AI Assistant.
    fireEvent.click(screen.getByRole("button", { name: "Next" }))
    expect(screen.getByText(COMPOSER_STEP_TEXT)).toBeInTheDocument()
    expect(screen.queryByText(`Click ${FILE_NAME} to open it.`)).toBeNull()
    expect(spotlight()).toEqual(haloed("cowork-tour-composer"))

    // Keyboard Escape dismisses the tour and records the seen-flag.
    await user.keyboard("{Escape}")
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
  })

  it("keeps keyboard focus inside the tour and off the workspace behind it", async () => {
    const user = userEvent.setup()
    renderTour()

    // Queried by id, not by role: while the tour is open the workspace behind
    // the dim is deliberately marked away from assistive tech, so role queries
    // (as a screen reader would) cannot reach it at all.
    const workspaceControl = document.getElementById("workspace-control")!
    expect(screen.queryByRole("button", { name: "Submit work" })).toBeNull()

    // A Tab that reaches a focus guard is redirected back into the popup on the
    // next animation frame, so each press has to settle before focus is read.
    // The redirect's frame was requested first, so it has run when this one does.
    const tabAndSettle = async (shift = false) => {
      await user.tab({ shift })
      await act(async () => {
        await new Promise((resolve) => requestAnimationFrame(resolve))
      })
    }

    // Tabbing round the popup's controls never escapes to the workspace.
    for (let press = 0; press < 6; press += 1) {
      await tabAndSettle()
      expect(popup().contains(document.activeElement)).toBe(true)
      expect(document.activeElement).not.toBe(workspaceControl)
    }

    // Shift+Tab off the first control stays inside too.
    for (let press = 0; press < 3; press += 1) {
      await tabAndSettle(true)
      expect(popup().contains(document.activeElement)).toBe(true)
      expect(document.activeElement).not.toBe(workspaceControl)
    }

    // Skip and Next stay reachable from inside the trap.
    expect(popup().contains(screen.getByRole("button", { name: "Skip tour" }))).toBe(true)
    expect(popup().contains(screen.getByRole("button", { name: "Next" }))).toBe(true)

    // Escape still ends the tour and hands the workspace back, to keyboard and
    // to assistive tech alike.
    await user.keyboard("{Escape}")
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
    expect(screen.getByRole("button", { name: "Submit work" })).toBe(workspaceControl)
    await tabAndSettle()
    expect(document.activeElement).toBe(workspaceControl)
  })

  it("re-measures the spotlight when the viewport geometry changes", () => {
    renderTour()
    expect(spotlight()).toEqual(haloed("cowork-tour-task"))

    // A resize moves the anchor with no React state change of its own; the tour
    // is subscribed to the same geometry events the popover repositions on.
    resized.set("cowork-tour-task", { x: 500, y: 20, width: 180, height: 240 })
    fireEvent(window, new Event("resize"))

    // The move lands the anchor on top of the preview anchor, so the halo gives
    // way on the two sides facing it.
    expect(spotlight()).toEqual({ left: "492px", top: "12px", width: "188px", height: "248px" })
    expect(screen.getByText("Read the task and objective here.")).toBeInTheDocument()
  })

  it("re-measures the spotlight when a layout shift translates the anchor", () => {
    // A sibling reflow moves the anchor without resizing it and without any
    // scroll: no resize event, no scroll event, nothing for a listener to hear.
    // Floating UI catches this with an IntersectionObserver, and so must the
    // cut-out.
    const { ours, fire } = stubIntersectionObserver()
    renderTour()
    expect(spotlight()).toEqual(haloed("cowork-tour-task"))
    expect(ours()).toHaveLength(1)

    // Browsers fire once on registration; with the box unchanged and the ratio
    // at its threshold, that callback reports nothing.
    fire(1)
    expect(spotlight()).toEqual(haloed("cowork-tour-task"))

    // Now the anchor is translated 220px down and the observer reports it.
    resized.set("cowork-tour-task", { x: 0, y: 260, width: 230, height: 240 })
    fire(1)

    expect(spotlight()).toEqual({ left: "0px", top: "252px", width: "238px", height: "256px" })
    // The stale margin is rebuilt for the anchor's new box, so the next shift
    // is caught too.
    expect(ours().length).toBeGreaterThan(1)
  })

  it("re-arms on a throttle when the anchor sits fully outside its margin box", () => {
    vi.useFakeTimers()
    try {
      const { ours, fire } = stubIntersectionObserver()
      renderTour()
      expect(ours()).toHaveLength(1)

      // Ratio 0 with an unchanged box: the anchor is fully outside. A partial
      // return would never cross a full threshold, so leaving this observer as
      // it stands would go deaf for the rest of the tour.
      fire(0)
      expect(ours()).toHaveLength(1)

      act(() => {
        vi.advanceTimersByTime(1000)
      })
      expect(ours()).toHaveLength(2)
      expect(ours()[1].options?.threshold).toBe(1e-7)

      // The re-armed observer picks the anchor up again on partial re-entry.
      resized.set("cowork-tour-task", { x: 0, y: 90, width: 230, height: 240 })
      fire(0.5)
      expect(spotlight()).toEqual({ left: "0px", top: "82px", width: "238px", height: "248px" })
    } finally {
      vi.useRealTimers()
    }
  })

  it("cancels the pending re-arm when the tour closes", () => {
    vi.useFakeTimers()
    try {
      const { ours, fire } = stubIntersectionObserver()
      renderTour()
      fire(0)
      expect(ours()).toHaveLength(1)

      fireEvent.click(screen.getByRole("button", { name: "Skip tour" }))
      expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()

      // The throttled re-arm must not outlive the watch that scheduled it.
      act(() => {
        vi.advanceTimersByTime(5000)
      })
      expect(ours()).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it("records the seen-flag as soon as it is shown, not only on dismissal", () => {
    renderTour()

    // Shown → already marked seen this browser, so a mid-tour close cannot re-raise it.
    expect(screen.getByRole("dialog", { name: "Workspace tour" })).toBeInTheDocument()
    expect(window.localStorage.getItem(SEEN_KEY)).toBe("1")
  })

  it("does not record the seen-flag when no step anchor is present", () => {
    render(<CoworkTour seenKey={SEEN_KEY} />)

    // Nothing to anchor to → nothing shown → nothing to remember.
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBeNull()
  })

  it("does not show an anchor under a hidden ancestor, and writes no seen-flag", () => {
    render(
      <>
        {/* Present in the DOM with real (stubbed) geometry, but under a hidden
            container — e.g. the collapsed Files pane. */}
        <div hidden>
          <div
            id="cowork-tour-files"
            ref={(element) => {
              if (element) element.getBoundingClientRect = () => measure("cowork-tour-files")
            }}
          />
        </div>
        <CoworkTour seenKey={SEEN_KEY} />
      </>,
    )

    // The only anchor is hidden, so no step displays as first and the seen-flag
    // is never written (the tour can still appear once the pane is opened).
    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(window.localStorage.getItem(SEEN_KEY)).toBeNull()
  })

  it("does not render once the seen-flag is set", () => {
    window.localStorage.setItem(SEEN_KEY, "1")
    renderTour()

    expect(screen.queryByRole("dialog", { name: "Workspace tour" })).toBeNull()
    expect(screen.queryByText("All the files you need are here.")).toBeNull()
    expect(document.querySelector('[data-slot="popover-backdrop"]')).toBeNull()
  })
})
