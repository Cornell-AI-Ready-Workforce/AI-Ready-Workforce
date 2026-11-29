import { test, type Browser } from "@e2e-dev/web"
import { expect, type Locator } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs `make qa-stack`; seed_qa_session.py publishes its family (the Recovery
// Day v3 pack: output_html_v1 Outputs, source_html_v1 and workbook Sources).
// Seeds a post-tour session. No model calls.
const DETAIL_READ = /\/api\/candidate\/[^/]+\/workspace\/artifacts\/[^/?]+(\?.*)?$/

// Records, in the page, whether "Opening file…" ever shows from now on.
function watchOpening(browser: Browser) {
  return browser.evaluate(() => {
    const watch = { openingSeen: false }
    ;(window as unknown as { e2eOpenWatch: typeof watch }).e2eOpenWatch = watch
    const check = () => {
      for (const status of document.querySelectorAll('[role="status"]')) {
        if (status.textContent?.includes("Opening file")) watch.openingSeen = true
      }
    }
    new MutationObserver(check).observe(document.body, { subtree: true, childList: true, characterData: true })
    return true
  })
}

const openingSeen = (browser: Browser) =>
  browser.evaluate(() => (window as unknown as { e2eOpenWatch: { openingSeen: boolean } }).e2eOpenWatch.openingSeen)

// The text the file shows: a source_html_v1 Source's text in its sandboxed
// frame, else the viewer's visible tab panel, an output page's shadow tree
// included (the e2e text reader walks open shadow roots).
async function shownText(browser: Browser, viewer: Locator, title: string) {
  // A Source frame's title is the file's path; its Files row drops the folder.
  const frame = `iframe[title$="${title}"]`
  if (await browser.locator(frame).count()) return ((await browser.frameLocator(frame).locator("body").textContent()) ?? "").trim()
  // An output page's text is in its shadow root, under its main element.
  const page = viewer.getByTestId("output-page").getByRole("main")
  if (await page.count()) return ((await page.textContent()) ?? "").trim()
  const panels = viewer.getByRole("tabpanel", { visible: true })
  return (await panels.count()) ? ((await panels.first().textContent()) ?? "").trim() : ""
}

async function openSeededWorkspace(app: { open: (path?: string) => Promise<void>; baseUrl: string | undefined }, browser: Browser) {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
}

test("a Files row shows the file from the loaded workspace copy before its detail read answers", { timeout: 120_000 }, async ({ app, screen, browser }) => {
  await openSeededWorkspace(app, browser)
  const files = screen.getByRole("complementary", "Files & activity")
  await expect(files).toBeVisible({ timeout: 60_000 })
  const source = files.getByRole("button", /^Open /).filter({ hasText: "Source · read only" }).first()
  const output = files.getByRole("button", /^Open /).filter({ hasText: "Revision" }).first()
  // Rows stay disabled until the workspace list has loaded.
  await expect(source).toBeEnabled({ timeout: 60_000 })
  await expect(output).toBeEnabled()

  // The first detail read of the clicked file is held until the file shows,
  // then released. Other reads, such as a poll of an open file, pass.
  let expected = ""
  let held: { release: () => void; done: boolean } | null = null
  await browser.route(DETAIL_READ, async (route) => {
    const path = new URL(route.request.url).pathname
    if (route.request.method !== "GET" || held || !expected || !path.endsWith(`/workspace/artifacts/${expected}`)) {
      await route.continue()
      return
    }
    const hold = { release: () => {}, done: false }
    const released = new Promise<void>((resolve) => { hold.release = resolve })
    held = hold
    await released
    await route.continue()
    hold.done = true
  })

  for (const row of [source, output]) {
    const title = (await row.getAttribute("aria-label"))!.replace(/^Open /, "")
    const artifactId = (await row.getAttribute("id"))!.replace(/^workspace-artifact-/, "")
    const viewer = screen.getByRole("region", title)
    await watchOpening(browser)
    held = null
    expected = artifactId
    await row.click()
    await expect.poll(() => held !== null, { message: `${title}: a held detail read` }).toBe(true)
    await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
    await expect.poll(async () => (await shownText(browser, viewer, title)).length, { message: `${title}: content while the detail read is held` }).toBeGreaterThan(0)
    expect(held!.done, `${title}: the detail read is still held`).toBe(false)
    expect(await openingSeen(browser), `${title}: "Opening file…" shown`).toBe(false)
    await app.screenshot(`file-open-held-${row === source ? "source" : "output"}`)
    held!.release()
    await expect.poll(() => held!.done, { message: `${title}: the released detail read` }).toBe(true)
    expected = ""
    await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
  }
})

test("a failed detail read shows an error over the open file", { timeout: 120_000 }, async ({ app, screen, browser }) => {
  await openSeededWorkspace(app, browser)
  const files = screen.getByRole("complementary", "Files & activity")
  await expect(files).toBeVisible({ timeout: 60_000 })
  const row = files.getByRole("button", /^Open /).filter({ hasText: "Source · read only" }).first()
  await expect(row).toBeEnabled({ timeout: 60_000 })
  const title = (await row.getAttribute("aria-label"))!.replace(/^Open /, "")
  const artifactId = (await row.getAttribute("id"))!.replace(/^workspace-artifact-/, "")

  // The first detail read after the route answers 500; later reads reach the API.
  const failed: string[] = []
  await browser.route(DETAIL_READ, async (route) => {
    if (route.request.method === "GET" && failed.length === 0) {
      failed.push(new URL(route.request.url).pathname)
      await route.fulfill({ status: 500, json: { detail: "E2E injected failure" } })
    } else {
      await route.continue()
    }
  })

  await row.click()
  const viewer = screen.getByRole("region", title)
  await expect(viewer.getByRole("alert")).toContainText("Couldn't open this file")
  expect(failed).toEqual([expect.stringMatching(new RegExp(`/workspace/artifacts/${artifactId}$`))])
  await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
  await expect(viewer.getByRole("tabpanel", { visible: true }).first()).toBeVisible()
  await expect.poll(async () => (await shownText(browser, viewer, title)).length, { message: `${title}: content under the error` }).toBeGreaterThan(0)
  await app.screenshot("file-open-detail-read-failed")

  // Opening the row again reads it again and clears the error.
  await row.click()
  await expect(viewer.getByRole("alert")).toHaveCount(0)
  await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
})
