import { type Browser, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { append, chartLabels, DECK, EMAIL, latestRevision, openFile, openHtmlSession } from "./support/html-formats"

// The output_html_v1 email and deck profiles of the html-formats-demo sample.
// Each test seeds its own post-tour session. No model calls.
const CC = "jordan.park@northwind.example"
const SLIDE1_NOTES = "Open with the headline: three regions on or near plan, West under."
const LONG_BULLET = " The two accounts are Ridgeline Supply and Coastal Outfitters; both paused in the first week of August and neither has a restart date yet.".repeat(10)

// The email header of each page in a region (the Work tab; a History
// revision's Before and After), as the page shows it: the mail look's drawn
// nodes (with their generated words) and the stored fields, in order, each with
// its display and outline style.
const emailHeaders = (browser: Browser, scope: string) =>
  browser.evaluate((scope: string) =>
    Array.from(document.querySelectorAll(`${scope} [data-testid="output-page"]`), (host) =>
      Array.from(host.shadowRoot?.querySelector("header[data-email]")?.children ?? [], (node) => ({
        drawn: node.getAttribute("data-aiw-render"),
        generated: getComputedStyle(node, "::before").content,
        generatedFrom: node.getAttribute("data-aiw-text"),
        field: node.getAttribute("data-field"),
        text: node.textContent ?? "",
        display: getComputedStyle(node).display,
        outline: getComputedStyle(node).outlineStyle,
      }))), scope)

type HeaderNode = Awaited<ReturnType<typeof emailHeaders>>[number][number]
// The drawn nodes a page shows, by role (L589).
const shownDrawn = (header: HeaderNode[]) => header.filter((node) => node.drawn !== null && node.display !== "none").map((node) => node.drawn)

test("the email shows the mail look and the date, with empty Cc and Bcc rows shown while editing and hidden read-only", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const { viewer, artifactId } = await openFile(screen, EMAIL)
  await expect(viewer.getByRole("tab", "Work")).toHaveAttribute("aria-selected", "true")
  const saved = await latestRevision(app, browser, sessionId, artifactId)
  // The stored email holds only the field values (H19).
  expect(saved.content).not.toContain("data-aiw-render")
  expect(saved.content).not.toMatch(/>(From|To|Cc|Bcc|Subject|Date)</)

  const [work] = await emailHeaders(browser, '[role="tabpanel"]')
  // The drawn words are CSS generated content, never DOM text.
  expect(shownDrawn(work)).toEqual(["avatar", "label-to", "label-cc", "label-bcc", "date"])
  expect(work.filter((node) => node.drawn !== null).map((node) => node.text)).toEqual(["", "", "", "", ""])
  expect(work.filter((node) => node.drawn !== null && node.drawn.startsWith("label-")).map((node) => node.generated)).toEqual(['"to"', '"Cc"', '"Bcc"'])
  expect(work.find((node) => node.drawn === "date")!.generatedFrom).toContain(String(new Date(String((saved as { created_at?: string }).created_at)).getFullYear()))
  expect(work.find((node) => node.field === "from")!.display).not.toBe("none")
  expect(work.at(-1)!.field).toBe("subject")
  for (const field of ["cc", "bcc"]) {
    const row = work.find((node) => node.field === field)!
    expect(row.text).toBe("")
    expect(row.display).not.toBe("none")
  }
  await app.screenshot("output-email-work")

  // A Cc value saves; the Bcc row stays empty.
  const cc = browser.locator('[data-testid="output-page"] p[data-field="cc"]')
  await cc.click()
  await browser.keyboard.type(CC)
  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()

  // History is read-only: the filled Cc row shows, the empty Bcc row and its label do not.
  await viewer.getByRole("tab", "History").click()
  const revision2 = viewer.getByRole("tabpanel", "History").getByRole("listitem").filter({ hasText: "Revision 2" })
  await revision2.getByRole("button", "View changes").click()
  await expect(revision2.getByRole("region", "Revision 2 changes")).toBeVisible()
  const [before, after] = await emailHeaders(browser, '[aria-label="Revision 2 changes"]')
  expect(shownDrawn(before)).toEqual(["avatar", "label-to", "date"])
  expect(before.find((node) => node.field === "from")!.display).not.toBe("none")
  expect(before.filter((node) => node.field === "cc" || node.field === "bcc").map((node) => node.display)).toEqual(["none", "none"])
  expect(shownDrawn(after)).toEqual(["avatar", "label-to", "label-cc", "date"])
  expect(after.find((node) => node.field === "cc")).toMatchObject({ text: CC, outline: "none" })
  expect(after.find((node) => node.field === "bcc")?.display).toBe("none")
  await app.screenshot("output-email-history")
})

test("the deck profile: the filmstrip, notes edited under it, a chart slide, and the overflow warning after a save", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const { viewer, artifactId } = await openFile(screen, DECK)
  const preview = viewer.getByRole("tabpanel", "Preview")
  const filmstrip = preview.getByRole("group", "Slides")
  await expect(filmstrip.getByRole("button", /^Slide \d$/)).toHaveCount(3)
  await expect(preview.getByRole("group", "Slide 1 of 3").getByRole("heading", "Q3 regional review")).toBeVisible()

  // Notes show under the filmstrip and edit there.
  await viewer.getByRole("button", "Notes").click()
  const notes = preview.getByRole("textbox", "Notes")
  await expect(notes).toHaveValue(SLIDE1_NOTES)
  await notes.fill(`${SLIDE1_NOTES} Then the West actions.`)
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()

  // The chart slide: the app draws the chart from the slide's table.
  await filmstrip.getByRole("button", "Slide 3").click()
  const slide3 = preview.getByRole("group", "Slide 3 of 3")
  await expect(slide3.getByRole("heading", "Q3 revenue by region")).toBeVisible()
  await expect.poll(() => chartLabels(browser)).toEqual(["North", "2.31", "South", "1.87", "East", "2.05", "West", "1.25"])
  await expect(notes).toHaveValue("Point to West, then move to the Q4 actions in the memo.")
  await app.screenshot("output-deck-chart-slide")

  // A bullet that runs past slide 2 saves, with the H16 warning.
  await filmstrip.getByRole("button", "Slide 2").click()
  const bullet = preview.getByRole("group", "Slide 2 of 3").getByRole("listitem").filter({ hasText: "Two West wholesale accounts" })
  await append(bullet, LONG_BULLET)
  await preview.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  await expect(preview.getByRole("status").filter({ hasText: "Text runs past" })).toHaveText("Text runs past the bottom of slide 2. Shorten it so it fits.")
  await app.screenshot("output-deck-overflow-warning")

  const saved = await latestRevision(app, browser, sessionId, artifactId)
  expect(saved.content).toContain(`${SLIDE1_NOTES} Then the West actions.`)
  expect(saved.content).toContain("Coastal Outfitters")
  await browser.reload()
  const reopened = await openFile(screen, DECK)
  await expect(reopened.viewer.getByText("Saved · revision 2")).toBeVisible()
  await reopened.viewer.getByRole("button", "Notes").click()
  await expect(reopened.viewer.getByRole("textbox", "Notes")).toHaveValue(`${SLIDE1_NOTES} Then the West actions.`)
})
