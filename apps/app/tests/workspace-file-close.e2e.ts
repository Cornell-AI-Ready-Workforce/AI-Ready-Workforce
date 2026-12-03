import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { append, MEMO, openFile, openHtmlSession } from "./support/html-formats"

// Closing an open workspace file. Each test seeds its own post-tour session.
// No model calls.
const CLOSE = "I will present these figures at Thursday’s review."

test("Close file and Esc close the open file, and its Files row opens it again", { timeout: 120_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const row = screen.getByRole("complementary", "Files & activity").getByRole("button", /^Open /).filter({ hasText: "Source · read only" }).first()
  await expect(row).toBeEnabled({ timeout: 60_000 })
  const title = (await row.getAttribute("aria-label"))!.replace(/^Open /, "")
  const viewer = screen.getByRole("region", title)

  await row.click()
  await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
  await viewer.getByRole("button", "Close file").click()
  await expect(viewer).toHaveCount(0)

  await row.click()
  await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
  // Esc is the viewer's own key: it closes the file from any control inside it.
  await viewer.getByRole("button", "Close file").press("Escape")

  await expect(viewer).toHaveCount(0)
  await expect(row).toBeEnabled()
})

test("Close file with unsaved changes asks first: Keep editing keeps the draft, Discard closes without saving", { tags: ["html-formats"], timeout: 180_000 }, async ({ screen, app, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  await append(page.getByText(CLOSE), " Draft B.")
  await expect(viewer.getByText("Unsaved changes")).toBeVisible()
  const dialog = screen.getByRole("alertdialog", "Discard unsaved changes?")

  await viewer.getByRole("button", "Close file").click()
  await dialog.getByRole("button", "Keep editing").click()
  await expect(dialog).toBeHidden()
  await expect(page.getByText(`${CLOSE} Draft B.`)).toBeVisible()

  await viewer.getByRole("button", "Close file").click()
  await dialog.getByRole("button", "Discard changes and close").click()
  await expect(viewer).toHaveCount(0)

  await openFile(screen, MEMO)
  await expect(page.getByText(CLOSE, { exact: true })).toBeVisible()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
})
