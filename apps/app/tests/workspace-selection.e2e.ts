import { test, type Browser } from "@e2e-dev/web"
import { expect, type Locator } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs `make qa-stack`; seed_qa_session.py publishes its family (the Recovery
// Day v3 pack, whose prose Sources are source_html_v1 pages in a sandboxed
// frame that scrolls inside itself). It seeds its own post-tour session. No
// model calls: Add to chat only stores context.
//
// The frame's text is out of reach of page code, so the test measures the
// selected paragraph's box through the frame locator, in window pixels.
type Box = { left: number; right: number; top: number; bottom: number }
type Point = { x: number; y: number }

// The toolbar is 36 px tall and sits 8 px from the line (context-selection.tsx,
// selection-toolbar.ts).
const GAP = 8
const TOOLBAR_HEIGHT = 36
// A line's text box sits inside its paragraph's box by up to half the leading.
const LINE_SLACK = 6
// A paragraph this tall has two or more lines.
const TWO_LINES = 40
// Below: the paragraph's first line this close to the frame's visible top
// leaves no room for the toolbar above it.
const NEAR_TOP = 12

const escapeRegExp = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")

const toolbarBox = (browser: Browser) =>
  browser.evaluate(() => {
    const toolbar = document.querySelector("[data-context-selection-action]")
    if (!toolbar) return null
    const { left, right, top, bottom } = toolbar.getBoundingClientRect()
    return { left, right, top, bottom }
  })

const centre = (box: { left: number; right: number }) => (box.left + box.right) / 2

async function boxOf(locator: Locator): Promise<Box | null> {
  const box = await locator.boundingBox()
  return box ? { left: box.x, right: box.x + box.width, top: box.y, bottom: box.y + box.height } : null
}

// architecture/source-html-v1.md § Bridge: the toolbar stays inside the frame's
// visible area, the frame cut by the window and by the viewer that clips it.
async function frameArea(browser: Browser, viewer: Locator, frame: string): Promise<Box> {
  const box = (await boxOf(browser.locator(frame)))!
  const pane = (await boxOf(viewer))!
  const size = await browser.evaluate(() => ({ width: window.innerWidth, height: window.innerHeight }))
  return {
    left: Math.max(box.left, pane.left, 0),
    right: Math.min(box.right, pane.right, size.width),
    top: Math.max(box.top, pane.top, 0),
    bottom: Math.min(box.bottom, pane.bottom, size.height),
  }
}

// A drag over a paragraph from its first character to the end of its last line.
async function selectParagraph(browser: Browser, box: Box) {
  const from: Point = { x: box.left + 1, y: box.top + LINE_SLACK }
  const to: Point = { x: box.right - 1, y: box.bottom - LINE_SLACK }
  await browser.mouse.move(from.x, from.y)
  await browser.mouse.down()
  await browser.mouse.move(from.x + 12, from.y)
  await browser.mouse.move((from.x + to.x) / 2, to.y)
  await browser.mouse.move(to.x, to.y)
  await browser.mouse.up()
}

// A paragraph of two or more lines, fully visible with room for the toolbar
// above it. The frame scrolls inside itself and a box is cut at its visible
// edge, so the wheel step below asserts that the frame scrolls far enough.
async function planParagraph(browser: Browser, viewer: Locator, frame: string) {
  const area = await frameArea(browser, viewer, frame)
  const paragraphs = await browser.frameLocator(frame).locator("p, li").all()
  for (const paragraph of paragraphs) {
    const box = await boxOf(paragraph)
    if (!box || box.bottom - box.top < TWO_LINES || !((await paragraph.textContent()) ?? "").trim()) continue
    if (box.top - area.top < GAP + TOOLBAR_HEIGHT + 2 * LINE_SLACK || box.bottom > area.bottom - LINE_SLACK) continue
    const scroll = box.top - area.top - NEAR_TOP
    return { paragraph, scroll }
  }
  return null
}

test("Add to chat sits above the first line, or below the last line when the first is near the frame's top, in a source_html_v1 Source", { timeout: 240_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const files = screen.getByRole("complementary", "Files & activity")
  const sources = files.getByRole("button", /^Open /).filter({ hasText: "Source · read only" })
  await expect(sources.first()).toBeEnabled({ timeout: 60_000 })

  // Use the first framed Source that has a paragraph to plan on.
  let plan: Awaited<ReturnType<typeof planParagraph>> = null
  let title = ""
  let frame = ""
  let viewer = screen.getByRole("region", "Candidate workspace")
  for (const row of await sources.all()) {
    title = (await row.getAttribute("aria-label"))!.replace(/^Open /, "")
    viewer = screen.getByRole("region", title)
    await row.click()
    await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
    // The frame's title is the file's path; its Files row drops the folder.
    frame = `iframe[title$="${title}"]`
    if (!(await browser.locator(frame).count())) continue
    await expect(browser.frameLocator(frame).locator("body")).toBeVisible()
    plan = await planParagraph(browser, viewer, frame)
    if (plan) break
  }
  expect(plan, "a source_html_v1 Source with a fully visible paragraph of two or more lines and room above it").not.toBeNull()

  // Above: the toolbar's bottom is 8 px over the paragraph's first line, and it
  // is centred over the line, inside the frame.
  const above = (await boxOf(plan!.paragraph))!
  await selectParagraph(browser, above)
  await expect.poll(async () => (await toolbarBox(browser)) !== null, { message: "Add to chat toolbar" }).toBe(true)
  const placedAbove = (await toolbarBox(browser))!
  const areaAbove = await frameArea(browser, viewer, frame)
  expect(placedAbove.top, "toolbar top inside the frame (px)").toBeGreaterThanOrEqual(areaAbove.top - 0.5)
  expect(Math.abs(above.top - placedAbove.bottom - GAP), "gap above the first line (px) minus 8").toBeLessThanOrEqual(LINE_SLACK)
  expect(centre(placedAbove), "toolbar centre (px)").toBeGreaterThanOrEqual(above.left)
  expect(centre(placedAbove), "toolbar centre (px)").toBeLessThanOrEqual(above.right)
  await app.screenshot("selection-source-above")

  // Add focuses the composer and creates one removable chip named by the API's
  // source label without the folder (L193).
  const added = browser.waitForResponse(/\/api\/candidate\/[^/]+\/workspace\/context$/)
  await screen.getByRole("button", "Add to chat").click()
  const response = await added
  expect(response.status).toBe(201)
  const sourceLabel = (await response.json<{ source_label: string }>()).source_label
  const chips = screen.getByRole("button", /^Remove context from /)
  await expect(chips).toHaveCount(1)
  await expect(chips.first()).toHaveAccessibleName(new RegExp(`^Remove context from ${escapeRegExp(sourceLabel.replace(/^(sources|outputs)\//, ""))}: `))
  await expect(screen.getByRole("textbox", "Ask the AI Assistant")).toBeFocused()
  await expect(browser.locator("[data-context-selection-action]")).toHaveCount(0)
  await chips.first().click()
  await expect(chips).toHaveCount(0)

  // Below: the wheel over the frame scrolls the paragraph to NEAR_TOP, so the
  // toolbar does not fit above it and goes 8 px under its last line.
  const before = await frameArea(browser, viewer, frame)
  await browser.mouse.move(centre(before), (before.top + before.bottom) / 2)
  await browser.mouse.wheel(0, plan!.scroll)
  let scrolled = above
  await expect.poll(async () => {
    const box = (await boxOf(plan!.paragraph))!
    const settled = box.top === scrolled.top
    scrolled = box
    return settled && box.top < above.top
  }, { message: "the wheel scrolled the paragraph up" }).toBe(true)
  const areaBelow = await frameArea(browser, viewer, frame)
  expect(scrolled.top, "first line top in the frame (px)").toBeGreaterThanOrEqual(areaBelow.top)
  expect(scrolled.top - areaBelow.top, "room above the first line (px)").toBeLessThan(GAP + TOOLBAR_HEIGHT)
  expect(scrolled.bottom + GAP + TOOLBAR_HEIGHT, "room below the last line (px)").toBeLessThanOrEqual(areaBelow.bottom)
  await selectParagraph(browser, scrolled)
  await expect.poll(async () => (await toolbarBox(browser)) !== null, { message: "Add to chat toolbar" }).toBe(true)
  const placedBelow = (await toolbarBox(browser))!
  expect(Math.abs(placedBelow.top - scrolled.bottom - GAP), "gap below the last line (px) minus 8").toBeLessThanOrEqual(LINE_SLACK)
  expect(placedBelow.bottom, "toolbar bottom inside the frame (px)").toBeLessThanOrEqual(areaBelow.bottom + 0.5)
  await app.screenshot("selection-source-below")
})
