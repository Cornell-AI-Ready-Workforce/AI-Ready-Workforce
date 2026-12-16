import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { test, type Browser } from "@e2e-dev/web"
import { expect, type Screen } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { adminToken } from "./support/operator-api"

// The task email flow (owner pick "B Notification", 11 Dec 2026) on the seeded
// Recovery Day v3 pack, whose primary source is an email. Needs `make qa-stack`;
// each test seeds its own fresh session, so the tour runs first. The smoke
// provider answers the send. No model calls.
const REPO_ROOT = fileURLToPath(new URL("../../../", import.meta.url))
const OPEN_STEP = /^Click (.+) to open it\.$/
const EDIT_STEP = "You can make changes manually too! Try typing something."
const REDIRECT = /^Open (.+) in the viewer$/

type OpenCounts = { opens: number; sourceOpens: number }

// The Python reader uses the seed helper's local env. It reads with this
// worker's shared admin token (AIW_API_TOKEN), so a read adds no token request
// to the API's per-minute budget. Only counts come back.
async function readOpenCounts(sessionId: string): Promise<OpenCounts> {
  const env = { ...process.env, AIW_API_TOKEN: await adminToken() }
  return new Promise((resolve, reject) => {
    execFile("uv", ["run", "--no-sync", "python", "apps/app/tests/support/source_open_readback.py", sessionId],
      { cwd: REPO_ROOT, env, timeout: 120_000 }, (error, stdout, stderr) => {
        if (error) reject(new Error(stderr.trim().split("\n").at(-1) || "Source open readback failed."))
        else resolve(JSON.parse(stdout) as OpenCounts)
      })
  })
}

// The source open count must reach 1 and then read 1 on every read for 5 s, so
// a late second open fails the check. A read above 1 fails it at once.
async function expectOneOpenHolds(sessionId: string) {
  const giveUpAt = Date.now() + 45_000
  let reachedAt: number | null = null
  for (;;) {
    const { sourceOpens } = await readOpenCounts(sessionId)
    expect(sourceOpens, "recorded source opens").toBeLessThanOrEqual(1)
    if (sourceOpens === 1) {
      reachedAt ??= Date.now()
      if (Date.now() - reachedAt > 5_000) return
    } else if (Date.now() > giveUpAt) {
      throw new Error("The source open count did not reach 1 within 45 s.")
    }
    await new Promise((resolve) => setTimeout(resolve, 500))
  }
}

// The email's place in the centred chat: "reserve", "note" or "window".
const slot = (browser: Browser) => browser.locator("[data-task-email]")
const notification = (screen: Screen) => screen.getByRole("article", /^New email from /)

// Seeds a fresh session, checks that the tour keeps the notification's place
// without showing it, and walks the tour to Done.
async function openAndFinishTour(app: Parameters<typeof openSeededSession>[0], screen: Screen, browser: Browser) {
  const seeded = await seedCandidateSession(app.baseUrl, "fresh")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)

  const tour = screen.getByRole("dialog", "Workspace tour")
  const next = tour.getByRole("button", "Next")
  await expect(tour).toBeVisible({ timeout: 60_000 })
  await expect(slot(browser)).toHaveAttribute("data-task-email", "reserve")

  await next.click()
  await next.click()
  const openStep = tour.getByText(OPEN_STEP)
  await expect(openStep).toBeVisible()
  const fileName = (await openStep.textContent())!.replace(OPEN_STEP, "$1")
  await screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${fileName}`).click()
  await expect(next).toBeEnabled()
  await next.click()
  await expect(tour.getByText(EDIT_STEP)).toBeVisible()
  await browser.keyboard.type(" E2E TOUR TYPING")
  await expect(next).toBeEnabled()
  const counter = tour.getByText(/^\d+ of \d+$/)
  const [current, total] = (await counter.textContent())!.split(" of ").map(Number)
  for (let step = current + 1; step <= total; step += 1) {
    await next.click()
    await expect(counter).toHaveText(`${step} of ${total}`)
  }
  // The notification waits for the tour's last step.
  await expect(slot(browser)).toHaveAttribute("data-task-email", "reserve")
  await tour.getByRole("button", "Done").click()
  await expect(tour).toBeHidden()
  return seeded
}

test(
  "the notification arrives after the tour, opens in the middle, then in the file pane, with one recorded open",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const seeded = await openAndFinishTour(app, screen, browser)

    const note = notification(screen)
    await expect(note).toBeVisible({ timeout: 15_000 })
    await expect(slot(browser)).toHaveAttribute("data-task-email", "note")
    await app.screenshot("task-email-notification")

    await note.getByRole("button", "Open email").click()
    const redirect = screen.getByRole("button", REDIRECT)
    await expect(redirect).toBeVisible()
    const label = (await redirect.getAttribute("aria-label"))!.replace(REDIRECT, "$1")
    await expect(slot(browser)).toHaveAttribute("data-task-email", "window")
    await expect(screen.getByRole("article", label)).toBeVisible()
    await app.screenshot("task-email-window")

    await redirect.click()
    const viewer = screen.getByRole("region", label)
    await expect(viewer).toBeVisible()
    await expect(slot(browser)).toHaveCount(0)
    await expect(screen.getByRole("article", label)).toHaveCount(0)
    await expect(notification(screen)).toHaveCount(0)
    await app.screenshot("task-email-file-pane")

    await browser.reload()
    await expect(screen.getByRole("region", "Candidate workspace")).toBeVisible({ timeout: 60_000 })
    // A negated matcher passes on its first read, and the email's place would
    // show only after the workspace loads. It must stay absent on every read
    // for 3 s after the workspace shows; one read that finds it fails the check.
    const workspaceAt = Date.now()
    let shown = false
    await expect
      .poll(
        async () => {
          shown ||= (await slot(browser).count()) > 0
          if (shown) return "shown"
          return Date.now() - workspaceAt > 3_000 ? "stayed absent" : "waiting"
        },
        { intervals: [100], timeout: 15_000 },
      )
      .toBe("stayed absent")

    // One reading of the email, one recorded source open: the read in the
    // middle records it, and the file pane does not read it again.
    await expectOneOpenHolds(seeded.sessionId)
  },
)

test(
  "a send before the email opens leaves one row at the top of the thread, and the row opens the email",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const seeded = await openAndFinishTour(app, screen, browser)
    await expect(notification(screen)).toBeVisible({ timeout: 15_000 })

    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await composer.fill("Where should I start?")
    await composer.press("Enter")

    const row = screen.getByRole("button", REDIRECT)
    await expect(row).toHaveCount(1)
    await expect(row).toBeVisible()
    await expect(slot(browser)).toHaveCount(0)
    await expect(notification(screen)).toHaveCount(0)
    const label = (await row.getAttribute("aria-label"))!.replace(REDIRECT, "$1")
    await app.screenshot("task-email-row")

    await row.click()
    await expect(screen.getByRole("region", label)).toBeVisible()
    await expect(screen.getByRole("button", REDIRECT)).toHaveCount(0)
    await app.screenshot("task-email-row-opened")
    await expectOneOpenHolds(seeded.sessionId)
  },
)

test(
  "a send while the email is open in the middle leaves the row, and the row opens the email with no second recorded open",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const seeded = await openAndFinishTour(app, screen, browser)
    const note = notification(screen)
    await expect(note).toBeVisible({ timeout: 15_000 })
    await note.getByRole("button", "Open email").click()
    await expect(slot(browser)).toHaveAttribute("data-task-email", "window")

    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await composer.fill("Where should I start?")
    await composer.press("Enter")

    await expect(slot(browser)).toHaveCount(0)
    const row = screen.getByRole("button", REDIRECT)
    await expect(row).toHaveCount(1)
    const label = (await row.getAttribute("aria-label"))!.replace(REDIRECT, "$1")
    await row.click()
    await expect(screen.getByRole("region", label)).toBeVisible()
    await expect(screen.getByRole("button", REDIRECT)).toHaveCount(0)
    await app.screenshot("task-email-window-row-opened")

    await expectOneOpenHolds(seeded.sessionId)
  },
)
