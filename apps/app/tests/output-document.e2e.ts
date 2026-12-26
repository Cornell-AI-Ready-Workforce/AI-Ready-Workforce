import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { append, caretAtEnd, chartLabels, EMAIL, latestRevision, MEMO, openFile, openHtmlSession, saveText, selectLine } from "./support/html-formats"

// The output_html_v1 document profile: the html-formats-demo memo, edited on
// the page. Each test seeds its own post-tour session. No model calls.
// The conflict test is the second client itself: it saves through the
// candidate API with the session cookies, outside the page.
const CLOSE = "I will present these figures at Thursday’s review."
const SUMMARY = "Three of four regions met or came close to plan in Q3. West is the exception. This memo gives the regional figures, the cause of the West gap and three actions for Q4."
const BULLET = "West missed plan by 11.3%."
const ACTION = "Confirm the West forecast"

test("a candidate edits the memo on the page, saves it, and reads the revision back after a reload", { tags: ["html-formats"], timeout: 240_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  let { viewer, page } = await openFile(screen, MEMO)
  await expect(viewer.getByRole("button", "History")).toHaveAttribute("aria-pressed", "false")
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  const bubble = screen.getByRole("toolbar", "Selection")

  // Typing on the page.
  const close = page.getByText(CLOSE)
  await append(close, " Questions to Alex.")
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()
  await expect(page.getByText(`${CLOSE} Questions to Alex.`)).toBeVisible()

  // Bold on a selection: the toolbar wraps it in strong.
  const heading = page.getByRole("heading", "Q3 regional sales: West under plan")
  await selectLine(browser, heading)
  await bubble.getByRole("button", "Bold").click()
  await expect(browser.locator('[data-testid="output-page"] h1 strong')).toHaveText("Q3 regional sales: West under plan")

  // Add item adds a list item after the caret's item.
  const list = page.getByRole("list")
  await list.getByRole("listitem").last().click()
  await bubble.getByRole("button", "Add item").click()
  await browser.keyboard.type(BULLET)
  await expect(list.getByRole("listitem")).toHaveCount(4)
  await expect(list.getByRole("listitem").last()).toHaveText(BULLET)

  // Add row after the last action, then Delete row on the first.
  const actions = page.getByRole("table").filter({ hasText: "Owner" })
  await actions.getByRole("cell", "From 9 Nov").click()
  await bubble.getByRole("button", "Add row").click()
  await browser.keyboard.type(ACTION)
  await expect(actions.getByRole("row")).toHaveCount(5)
  await actions.getByRole("cell", "13 Nov").click()
  await bubble.getByRole("button", "Delete row").click()
  await expect(actions.getByRole("row")).toHaveCount(4)
  await expect(actions.getByRole("cell", "Meet the two paused wholesale accounts")).toHaveCount(0)
  await expect(actions.getByRole("row").last()).toContainText(ACTION)

  // A chart cell edit draws the chart again from its table.
  expect(await chartLabels(browser)).toContain("1.25")
  const west = page.getByRole("figure", "Q3 revenue by region ($M)").getByRole("cell", "1.25")
  await caretAtEnd(west)
  for (let index = 0; index < 4; index += 1) await browser.keyboard.press("Backspace")
  await browser.keyboard.type("1.42")
  await expect.poll(() => chartLabels(browser)).toContain("1.42")
  expect(await chartLabels(browser)).not.toContain("1.25")
  await app.screenshot("output-memo-draft")

  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()

  // A reload reads revision 2 from the API.
  await browser.reload()
  ;({ viewer, page } = await openFile(screen, MEMO))
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  await expect(page.getByText(`${CLOSE} Questions to Alex.`)).toBeVisible()
  await expect(browser.locator('[data-testid="output-page"] h1 strong')).toHaveText("Q3 regional sales: West under plan")
  await expect(page.getByRole("list").getByRole("listitem")).toHaveCount(4)
  await expect(page.getByRole("cell", ACTION)).toBeVisible()
  await expect(page.getByRole("cell", "Meet the two paused wholesale accounts")).toHaveCount(0)
  await expect.poll(() => chartLabels(browser)).toContain("1.42")

  await viewer.getByRole("button", "History").click()
  const revision2 = viewer.getByRole("region", "History").getByRole("listitem").filter({ hasText: "Revision 2" })
  await revision2.getByRole("button", "Revision details").click()
  await expect(revision2.getByText("Manual save")).toBeVisible()
  await app.screenshot("output-memo-history")
})

test("Undo and Redo step through typing, and switching files with unsaved changes asks first", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  const close = page.getByText(CLOSE)

  await append(close, " Draft A.")
  await expect(page.getByText(`${CLOSE} Draft A.`)).toBeVisible()
  await browser.keyboard.press("ControlOrMeta+z")
  await expect(page.getByText(CLOSE)).toBeVisible()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  await browser.keyboard.press("ControlOrMeta+Shift+z")
  await expect(page.getByText(`${CLOSE} Draft A.`)).toBeVisible()
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()

  // H8: another file asks before the draft goes. Keep editing keeps it.
  const files = screen.getByRole("complementary", "Files & activity")
  await files.getByRole("button", `Open ${EMAIL}`).click()
  const dialog = screen.getByRole("alertdialog", "Discard unsaved changes?")
  await expect(dialog).toBeVisible()
  await dialog.getByRole("button", "Keep editing").click()
  await expect(viewer.getByRole("heading", MEMO)).toBeVisible()
  await expect(page.getByText(`${CLOSE} Draft A.`)).toBeVisible()

  await files.getByRole("button", `Open ${EMAIL}`).click()
  await dialog.getByRole("button", "Discard changes and open file").click()
  await expect(viewer.getByRole("heading", EMAIL)).toBeVisible()
  await files.getByRole("button", `Open ${MEMO}`).click()
  await expect(viewer.getByRole("heading", MEMO)).toBeVisible()
  await expect(page.getByText(CLOSE)).toBeVisible()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  await app.screenshot("output-memo-discarded")
})

test("a chart cell that is not a number is refused before the save, with the chart_value message", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  const west = page.getByRole("figure", "Q3 revenue by region ($M)").getByRole("cell", "1.25")
  await append(west, " approx")
  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByRole("alert")).toHaveText("A chart cell holds a number, such as 1.2 or $1,250. Edit the cell and try again.")
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()
  await app.screenshot("output-memo-chart-refused")

  // Cancel, then Discard (L635), restores the saved file; the chart draws the saved value.
  await viewer.getByRole("button", "Cancel").click()
  await screen.getByRole("alertdialog", "Discard unsaved changes?").getByRole("button", "Discard").click()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  await expect(page.getByRole("figure", "Q3 revenue by region ($M)").getByRole("cell", "1.25")).toBeVisible()
  await expect.poll(() => chartLabels(browser)).toContain("1.25")
})

test("a save that meets a newer revision from another client shows the latest version, and Return to editor saves both edits", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const { viewer, page, artifactId } = await openFile(screen, MEMO)
  await append(page.getByText(CLOSE), " This tab.")
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()

  // A second client of the session saves the summary first, on revision 1.
  const other = await saveText(app, browser, sessionId, artifactId, "m-p-sum", SUMMARY, `${SUMMARY} Other tab.`)
  expect(other.revision_number).toBe(2)

  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  const latest = viewer.getByRole("alert").filter({ hasText: "Latest saved version" })
  await expect(latest).toBeVisible()
  await expect(latest.getByText(`${SUMMARY} Other tab.`)).toBeVisible()
  await expect(latest.getByRole("button", "Load latest")).toBeVisible()
  await app.screenshot("output-memo-conflict")

  // Return to editor puts the draft on revision 2: both edits show, and Save writes revision 3.
  await latest.getByRole("button", "Return to editor").click()
  await expect(latest).toBeHidden()
  await expect(page.getByText(`${SUMMARY} Other tab.`)).toBeVisible()
  await expect(page.getByText(`${CLOSE} This tab.`)).toBeVisible()
  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 3")).toBeVisible()
  const saved = await latestRevision(app, browser, sessionId, artifactId)
  expect(saved.revision_number).toBe(3)
  expect(saved.content).toContain(`${SUMMARY} Other tab.`)
  expect(saved.content).toContain(`${CLOSE} This tab.`)
})
