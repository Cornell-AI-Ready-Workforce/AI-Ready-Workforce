import { type Browser, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { MEMO, openFile, openHtmlSession } from "./support/html-formats"

// L743: on an output document a click starts the edit and shows the caret
// alone; a click off every text element edits the nearest line; an edit begun
// from the keyboard keeps the focus outline. The html-formats-demo memo; each
// test seeds its own post-tour session. No model calls.
const WEST = "West revenue was $1.25M, 22% under its $1.60M plan. The shortfall started in August, when two wholesale accounts paused orders."
const CLOSE = "I will present these figures at Thursday’s review."

// The element in edit on the open output and how the page draws it.
const editing = (browser: Browser) =>
  browser.evaluate(() => {
    const host = document.querySelector('[data-testid="output-page"]')!
    const element = host.shadowRoot!.querySelector("[contenteditable]")
    return {
      id: element?.getAttribute("data-id") ?? null,
      outline: element ? getComputedStyle(element).outlineStyle : null,
      keyboard: host.hasAttribute("data-output-keyboard"),
    }
  })

// Scrolls the open output's scroll box to its end, so the space under the last line shows.
const scrollToEnd = (browser: Browser) =>
  browser.evaluate(() => {
    let box: Element | null = document.querySelector('[data-testid="output-page"]')
    while (box && !(box.scrollHeight > box.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement
    if (box) box.scrollTop = box.scrollHeight
    return box !== null
  })

test("a click in the margin beside a line puts the caret at the end of that line", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  const west = page.getByText(WEST)
  await west.scrollIntoView()
  const [pageBox, lineBox] = [await page.boundingBox(), await west.boundingBox()]

  // Halfway between the page's left edge and the text column, at the line's first row.
  await page.click({ position: { x: (lineBox!.x - pageBox!.x) / 2, y: lineBox!.y - pageBox!.y + 10 } })
  await browser.keyboard.type(" Checked against the dashboard.")
  await app.screenshot("output-click-margin")

  await expect(page.getByText(`${WEST} Checked against the dashboard.`)).toBeVisible()
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()
})

test("a click under the last line of a document puts the caret at the end of that line", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  const close = page.getByText(CLOSE)
  await scrollToEnd(browser)
  const [pageBox, lineBox] = [await page.boundingBox(), await close.boundingBox()]
  const below = lineBox!.y + lineBox!.height + 12
  if (below >= pageBox!.y + pageBox!.height) throw new Error("the page shows no space under its last line")

  await page.click({ position: { x: lineBox!.x - pageBox!.x + 40, y: below - pageBox!.y } })
  await browser.keyboard.type(" Questions to Alex.")

  await expect(page.getByText(`${CLOSE} Questions to Alex.`)).toBeVisible()
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()
})

test("an edit begun by a click shows the caret with no outline", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { page } = await openFile(screen, MEMO)

  await page.getByText(WEST).click()
  await expect.poll(async () => (await editing(browser)).id).toBe("m-p-west")
  await app.screenshot("output-click-caret-only")

  expect(await editing(browser)).toEqual({ id: "m-p-west", outline: "none", keyboard: false })
})

test("an edit begun from the keyboard outlines the element in edit", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { page } = await openFile(screen, MEMO)
  await page.getByRole("cell", "J. Park").click()
  await expect.poll(async () => (await editing(browser)).id).toBe("m-a-r1c2")

  // Tab moves the edit to the next cell of the actions table.
  await browser.keyboard.press("Tab")
  await expect.poll(async () => (await editing(browser)).id).toBe("m-a-r1c3")
  await app.screenshot("output-keyboard-outline")

  expect(await editing(browser)).toEqual({ id: "m-a-r1c3", outline: "solid", keyboard: true })
})
