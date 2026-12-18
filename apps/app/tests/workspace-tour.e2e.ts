import { test } from "@e2e-dev/web"
import { expect, type Locator } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs `make qa-stack`; seed_qa_session.py publishes its family (the Recovery
// Day v3 pack, whose Outputs are output_html_v1 pages). Each test seeds its own
// fresh session, so the tour runs on first open. No model calls.
const OPEN_STEP = /^Click (.+) to open it\.$/
const EDIT_STEP = "You can make changes manually too! Try typing something."
const EDIT_WAIT = "Type in the file to continue."
const TOUR_TYPING = " E2E TOUR TYPING"

// The output page's text, its shadow tree included: the tour's typing must
// leave it unchanged.
// An output page draws in a shadow root: its text is read from its main element.
const pageText = async (page: Locator) => (await page.textContent()) ?? ""

test(
  "the tour waits on the open and edit steps and does not save its typing",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const seeded = await seedCandidateSession(app.baseUrl, "fresh")
    await browser.setViewport({ width: 1440, height: 900 })
    await openSeededSession(app, browser, seeded)

    const tour = screen.getByRole("dialog", "Workspace tour")
    const next = tour.getByRole("button", "Next")
    await expect(tour).toBeVisible({ timeout: 60_000 })
    await next.click()
    await next.click()

    // Open step: the copy names one Output row, the spotlight sits on it, and there is no Next.
    const openStep = tour.getByText(OPEN_STEP)
    await expect(openStep).toBeVisible()
    const fileName = (await openStep.textContent())!.replace(OPEN_STEP, "$1")
    await expect(next).toHaveCount(0)
    const files = screen.getByRole("complementary", "Files & activity")
    const row = files.getByRole("region", "Outputs").getByRole("button", `Open ${fileName}`)
    await expect(row).toBeVisible()
    // The Next it pressed is gone, so the step takes the keyboard to the row,
    // two frames after Base UI gives the popup focus back.
    const focusedLabel = () => browser.evaluate(() => document.activeElement?.getAttribute("aria-label") ?? null)
    await expect.poll(focusedLabel).toBe(`Open ${fileName}`)
    // The spotlight moves from the previous anchor, so wait for it to cover the row.
    const rowBox = (await row.boundingBox())!
    const spotlight = browser.locator("[data-cowork-tour-spotlight]")
    await expect
      .poll(async () => {
        const box = (await spotlight.boundingBox())!
        return box.x <= rowBox.x + 0.5 && box.y <= rowBox.y + 0.5 &&
          box.x + box.width >= rowBox.x + rowBox.width - 0.5 && box.y + box.height >= rowBox.y + rowBox.height - 0.5
      })
      .toBe(true)
    // Focus stays on the row once the spotlight has settled.
    expect(await focusedLabel()).toBe(`Open ${fileName}`)
    await app.screenshot("tour-open-step")

    // Another row neither opens on a pointer click (the shields take it) nor on Enter.
    const viewer = screen.getByRole("region", fileName)
    const otherNames = (await files.getByRole("button", /^Open /).all()).map((other) => other.getAttribute("aria-label"))
    const otherName = (await Promise.all(otherNames)).find((name) => name !== `Open ${fileName}`)!
    const other = files.getByRole("button", otherName)
    const otherBox = (await other.boundingBox())!
    await screen.tapAt({ x: otherBox.x + otherBox.width / 2, y: otherBox.y + otherBox.height / 2 })
    await other.press("Enter")
    await expect(screen.getByRole("region", otherName.replace(/^Open /, ""))).not.toBeVisible()
    await expect(viewer).not.toBeVisible()
    await expect(openStep).toBeVisible()

    // The spotlighted row opens the file; Next appears and the step waits for it.
    await row.click()
    await expect(viewer.getByRole("heading", fileName, { level: 2 })).toBeVisible()
    await expect(next).toBeVisible()
    const page = viewer.getByTestId("output-page").getByRole("main")
    await expect(page).toBeVisible()
    const original = await pageText(page)
    expect(original.length).toBeGreaterThan(0)

    // The open step must hold while the candidate reads: the 65 s wait is the
    // behaviour under test, so it is a timed wait, not a readiness wait.
    await browser.evaluate(() => {
      const state = window as unknown as { e2eTourWatch?: { start: number; changed: boolean } }
      const dialog = document.querySelector('[role="dialog"][aria-label="Workspace tour"]')!
      const before = dialog.textContent
      const watch = { start: performance.now(), changed: false }
      state.e2eTourWatch = watch
      new MutationObserver(() => {
        if (document.querySelector('[role="dialog"][aria-label="Workspace tour"]')?.textContent !== before) watch.changed = true
      }).observe(document.body, { subtree: true, childList: true, characterData: true })
      return true
    })
    await expect
      .poll(() => browser.evaluate(() => performance.now() - (window as unknown as { e2eTourWatch: { start: number } }).e2eTourWatch.start), {
        timeout: 75_000,
        intervals: [1_000],
      })
      .toBeGreaterThanOrEqual(65_000)
    expect(await browser.evaluate(() => (window as unknown as { e2eTourWatch: { changed: boolean } }).e2eTourWatch.changed)).toBe(false)
    await expect(openStep).toBeVisible()
    await expect(next).toBeEnabled()

    // Edit step: Next is disabled until the candidate types in the open file.
    await next.click()
    await expect(tour.getByText(EDIT_STEP)).toBeVisible()
    await expect(next).toBeDisabled()
    // While Next is held, a second line says why, and a press on the popup or
    // on the held Next leaves the caret in the file (L773).
    const waitLine = tour.getByText(EDIT_WAIT)
    await expect(waitLine).toBeVisible()
    await app.screenshot("tour-edit-step-wait")
    const nextBox = (await next.boundingBox())!
    await screen.tapAt({ x: nextBox.x + nextBox.width / 2, y: nextBox.y + nextBox.height / 2 })
    await tour.getByText(EDIT_STEP).click()
    // The step puts the caret at the end of the page's last body element, and
    // the presses above leave it there, so the keys type into the page with no
    // click in it.
    await browser.keyboard.type(TOUR_TYPING)
    await expect(page).toContainText(TOUR_TYPING.trim())
    await expect(next).toBeEnabled()
    await expect(waitLine).toBeHidden()

    // Finish the tour from the step counter.
    const counter = tour.getByText(/^\d+ of \d+$/)
    const [current, total] = (await counter.textContent())!.split(" of ").map(Number)
    for (let step = current + 1; step <= total; step += 1) {
      await next.click()
      await expect(counter).toHaveText(`${step} of ${total}`)
    }
    await tour.getByRole("button", "Done").click()
    await expect(tour).toBeHidden()

    // The tour closed the file it opened when it left the edit step. Its typing
    // is discarded: same text and one History entry.
    await expect(viewer).toBeHidden()
    await app.screenshot("tour-done-no-file-open")
    await row.click()
    await expect(viewer.getByRole("heading", fileName, { level: 2 })).toBeVisible()
    await expect.poll(() => pageText(page)).toBe(original)
    await viewer.getByRole("tab", "History").click()
    const history = viewer.getByText(/^Revision \d+$/)
    await expect(history).toHaveCount(1)
    const revision = (await history.textContent())!
    await app.screenshot("tour-history-after")

    await browser.reload()
    await expect(screen.getByRole("region", "Candidate workspace")).toBeVisible({ timeout: 60_000 })
    // A precondition only: the seen flag is set. The hold below proves the tour stayed hidden.
    const seenKey = `aiw:cowork-tour-seen:${seeded.sessionId}`
    expect(await browser.evaluate((key: string) => window.localStorage.getItem(key), seenKey)).toBe("1")
    // A negated matcher passes on its first read, but the tour opens after its
    // anchors resolve in a mount effect, not in the first render. The tour must
    // stay hidden on every read for 2 s after the workspace shows; one visible
    // read fails the check.
    const workspaceAt = Date.now()
    let shown = false
    await expect
      .poll(
        async () => {
          shown ||= await tour.isVisible()
          if (shown) return "shown"
          return Date.now() - workspaceAt > 2_000 ? "stayed hidden" : "waiting"
        },
        { intervals: [100], timeout: 10_000 },
      )
      .toBe("stayed hidden")

    // After the reload the file still has only the revision it had before the tour.
    await row.click()
    await viewer.getByRole("tab", "History").click()
    await expect(viewer.getByText(/^Revision \d+$/)).toHaveText([revision])
  },
)

test("Esc leaves the tour open inside the editor, and Next drops the typing (L749)", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "fresh")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)

  const tour = screen.getByRole("dialog", "Workspace tour")
  const next = tour.getByRole("button", "Next")
  await expect(tour).toBeVisible({ timeout: 60_000 })
  await next.click()
  await next.click()
  const openStep = tour.getByText(OPEN_STEP)
  await expect(openStep).toBeVisible()
  const fileName = (await openStep.textContent())!.replace(OPEN_STEP, "$1")
  await screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${fileName}`).click()
  const viewer = screen.getByRole("region", fileName)
  await expect(viewer.getByRole("heading", fileName, { level: 2 })).toBeVisible()
  const page = viewer.getByTestId("output-page").getByRole("main")
  await expect(page).toBeVisible()
  const original = await pageText(page)
  expect(original.length).toBeGreaterThan(0)

  await next.click()
  await expect(tour.getByText(EDIT_STEP)).toBeVisible()
  await browser.keyboard.type(TOUR_TYPING)
  await expect(page).toContainText(TOUR_TYPING.trim())
  await expect(next).toBeEnabled()
  await browser.keyboard.press("Escape")

  await expect(tour.getByText(EDIT_STEP)).toBeVisible()
  await expect(next).toBeEnabled()
  await next.click()
  await expect(tour.getByText(EDIT_STEP)).toBeHidden()
  // The open tour hides the rest of the page from the accessibility tree, so
  // finish its last steps before the page is read.
  await next.click()
  await next.click()
  await tour.getByRole("button", "Done").click()
  await expect(tour).toBeHidden()
  // Leaving the edit step closed the file; it opens again on its saved text.
  await expect(viewer).toBeHidden()
  await screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${fileName}`).click()
  await expect.poll(() => pageText(page)).toBe(original)
})

test("Files stays open during the tour, and a reload brings the tour back from its first step (L751)", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "fresh")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)

  const tour = screen.getByRole("dialog", "Workspace tour")
  const next = tour.getByRole("button", "Next")
  const counter = tour.getByText(/^\d+ of \d+$/)
  await expect(tour).toBeVisible({ timeout: 60_000 })
  await next.click()
  await next.click()
  const openStep = tour.getByText(OPEN_STEP)
  await expect(openStep).toBeVisible()
  const fileName = (await openStep.textContent())!.replace(OPEN_STEP, "$1")
  const files = screen.getByRole("complementary", "Files & activity")

  // The Files toggle is natively disabled on a do-it step, so neither the
  // keyboard nor the pointer reaches it, and the separator next to Files cannot
  // collapse the panel.
  const toggle = screen.getByRole("button", "Hide Files")
  await expect(toggle).toBeDisabled()
  await expect(toggle).toHaveAttribute("aria-expanded", "true")
  const separator = screen.getByRole("separator", "Resize conversation and files")
  await separator.press("End")
  await separator.press("Home")
  await expect(files).toBeVisible()
  await expect(openStep).toBeVisible()

  // The open file's close button is disabled while the step owns the file.
  await files.getByRole("button", `Open ${fileName}`).click()
  const viewer = screen.getByRole("region", fileName)
  await expect(viewer.getByRole("heading", fileName, { level: 2 })).toBeVisible()
  await expect(viewer.getByRole("button", "Close file")).toBeDisabled()
  await next.click()
  await expect(tour.getByText(EDIT_STEP)).toBeVisible()
  await expect(viewer.getByRole("button", "Close file")).toBeDisabled()
  await app.screenshot("tour-edit-step-files-held")

  // A reload during the tour shows it again from the first step, and the seen
  // flag stays unwritten until the last step.
  await browser.reload()
  await expect(tour).toBeVisible({ timeout: 60_000 })
  await expect(tour.getByText("Read the task here.")).toBeVisible()
  await expect(counter).toHaveText(/^1 of \d+$/)
  const seenKey = `aiw:cowork-tour-seen:${seeded.sessionId}`
  expect(await browser.evaluate((key: string) => window.localStorage.getItem(key), seenKey)).toBeNull()
  await app.screenshot("tour-after-reload")
})
