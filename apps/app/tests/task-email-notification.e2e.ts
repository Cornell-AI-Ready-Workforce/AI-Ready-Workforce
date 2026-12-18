import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { test, type Browser } from "@e2e-dev/web"
import { expect, type Screen } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { adminToken } from "./support/operator-api"

// The task email flow (owner pick "B Notification", 11 Dec 2026; L764) on the
// seeded Recovery Day v3 pack, whose primary source is an email. Needs
// `make qa-stack`; each test seeds its own fresh session, so the tour runs
// first. The smoke provider answers the send. No model calls.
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

// The email's place in the empty chat: "note" or "window".
const slot = (browser: Browser) => browser.locator("[data-task-email]")
const notification = (screen: Screen) => screen.getByRole("article", /^New email from /)
const SOURCE_LABEL = "Source · read only"

// The email's place is at rest: no animation runs in it, the fading copy of the
// notification is gone, and the card shows at full opacity.
const emailAtRest = (browser: Browser) =>
  browser.evaluate(() => {
    const place = document.querySelector("[data-task-email]")
    const card = place?.firstElementChild
    if (!place || !card) return false
    return (
      place.getAnimations({ subtree: true }).length === 0 &&
      document.querySelectorAll('article[aria-hidden="true"][inert]').length === 0 &&
      getComputedStyle(card).opacity === "1"
    )
  })

async function expectEmailAtRest(browser: Browser) {
  await expect.poll(() => emailAtRest(browser), { intervals: [100], timeout: 10_000 }).toBe(true)
}

// The top edge of the composer's draft box in the page, in px.
const composerTop = (browser: Browser) =>
  browser.evaluate(() => document.querySelector("#cowork-tour-composer form")!.getBoundingClientRect().top)

async function expectComposerAt(browser: Browser, top: number) {
  expect(Math.abs((await composerTop(browser)) - top), "composer top moved (px)").toBeLessThanOrEqual(1)
}

const HINT_TITLE = "Need something to start with?"

// The tops of the notification and the draft box, the hint's top when it
// shows, the notification's bottom, and the top of the chat under its strips,
// in px.
const places = (browser: Browser) =>
  browser.evaluate((title: string) => {
    const slot = document.querySelector("[data-task-email]")!
    const card = slot.querySelector("article")!.getBoundingClientRect()
    const hint = Array.from(document.querySelectorAll("[aria-live] p")).find((node) => node.textContent === title)
    return {
      chat: slot.parentElement!.firstElementChild!.getBoundingClientRect().bottom,
      card: card.top,
      cardBottom: card.bottom,
      composer: document.querySelector("#cowork-tour-composer form")!.getBoundingClientRect().top,
      hint: hint ? hint.closest("[aria-live]")!.getBoundingClientRect().top : null,
    }
  }, HINT_TITLE)

async function expectSamePlaces(browser: Browser, before: { card: number; composer: number }, state: string) {
  const now = await places(browser)
  expect(Math.abs(now.card - before.card), `notification top moved with the hint ${state} (px)`).toBeLessThanOrEqual(1)
  expect(Math.abs(now.composer - before.composer), `composer top moved with the hint ${state} (px)`).toBeLessThanOrEqual(1)
  return now
}

// Sends one message and checks that the composer did not move.
async function sendAndKeepComposer(screen: Screen, browser: Browser, body: string) {
  const top = await composerTop(browser)
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  await composer.fill(body)
  await composer.press("Enter")
  await expect(screen.getByRole("main").getByText(body).first()).toBeVisible()
  await expectComposerAt(browser, top)
}

// Nothing of the email is left in the chat: no notification, no email, no row.
async function expectNoEmailInChat(screen: Screen, browser: Browser) {
  await expect(slot(browser)).toHaveCount(0)
  await expect(notification(screen)).toHaveCount(0)
  await expect(screen.getByRole("button", REDIRECT)).toHaveCount(0)
}

// The brief's link to the primary source: the email.
const briefLink = (screen: Screen) => screen.getByLabel("Task instructions").getByRole("button", /^Open /).first()

// Seeds a fresh session, checks that the tour shows nothing of the email, and
// walks the tour to Done. Returns the composer's top during the tour.
async function openAndFinishTour(app: Parameters<typeof openSeededSession>[0], screen: Screen, browser: Browser) {
  const seeded = await seedCandidateSession(app.baseUrl, "fresh")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)

  const tour = screen.getByRole("dialog", "Workspace tour")
  const next = tour.getByRole("button", "Next")
  await expect(tour).toBeVisible({ timeout: 60_000 })
  await expect(slot(browser)).toHaveCount(0)

  await next.click()
  await next.click()
  const openStep = tour.getByText(OPEN_STEP)
  await expect(openStep).toBeVisible()
  const fileName = (await openStep.textContent())!.replace(OPEN_STEP, "$1")
  await screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${fileName}`).click()
  // The open step moves on by itself once the file is open (L775).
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
  await expect(slot(browser)).toHaveCount(0)
  const tourTop = await composerTop(browser)
  await tour.getByRole("button", "Done").click()
  await expect(tour).toBeHidden()
  return { seeded, tourTop }
}

test(
  "the notification arrives after the tour, opens in the chat with no source label, then in the file pane, with one recorded open",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const { seeded, tourTop } = await openAndFinishTour(app, screen, browser)

    const note = notification(screen)
    await expect(note).toBeVisible({ timeout: 15_000 })
    await expect(slot(browser)).toHaveAttribute("data-task-email", "note")
    await expect(screen.getByRole("main").getByText("AI Assistant", { exact: true })).toHaveCount(0)
    // The composer is at the bottom from the start: the notification moves nothing.
    await expectComposerAt(browser, tourTop)
    await expectEmailAtRest(browser)
    await app.screenshot("task-email-notification")

    await note.getByRole("button", "Open email").click()
    const redirect = screen.getByRole("button", REDIRECT)
    await expect(redirect).toBeVisible()
    const label = (await redirect.getAttribute("aria-label"))!.replace(REDIRECT, "$1")
    await expect(slot(browser)).toHaveAttribute("data-task-email", "window")
    const email = screen.getByRole("article", label)
    await expect(email).toBeVisible()
    await expect(email.getByText(SOURCE_LABEL)).toHaveCount(0)
    await expectComposerAt(browser, tourTop)
    await expectEmailAtRest(browser)
    await app.screenshot("task-email-window")

    await redirect.click()
    const viewer = screen.getByRole("region", label)
    await expect(viewer).toBeVisible()
    await expect(viewer.getByText(SOURCE_LABEL)).toBeVisible()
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
    // chat records it, and the file pane does not read it again.
    await expectOneOpenHolds(seeded.sessionId)

    // Without the notification the first send does not move the composer either.
    await sendAndKeepComposer(screen, browser, "Where should I start?")
    await app.screenshot("task-email-after-reload-send")
  },
)

test(
  "a send before the email opens takes the notification away, leaves no row, and the brief link opens the email",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const { seeded } = await openAndFinishTour(app, screen, browser)
    await expect(notification(screen)).toBeVisible({ timeout: 15_000 })

    await sendAndKeepComposer(screen, browser, "Where should I start?")
    await expectNoEmailInChat(screen, browser)
    await app.screenshot("task-email-after-send")
    const { sourceOpens } = await readOpenCounts(seeded.sessionId)
    expect(sourceOpens, "a send records no source open").toBe(0)

    const link = briefLink(screen)
    const label = (await link.getAttribute("aria-label"))!.replace(/^Open /, "")
    await link.click()
    const viewer = screen.getByRole("region", label)
    await expect(viewer).toBeVisible()
    await expect(viewer.getByText(SOURCE_LABEL)).toBeVisible()
    await expectNoEmailInChat(screen, browser)
    await app.screenshot("task-email-brief-opened")
    await expectOneOpenHolds(seeded.sessionId)
  },
)

test(
  "a send while the email is open in the chat takes it away, and the brief link opens it with no second recorded open",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    const { seeded } = await openAndFinishTour(app, screen, browser)
    const note = notification(screen)
    await expect(note).toBeVisible({ timeout: 15_000 })
    await note.getByRole("button", "Open email").click()
    await expect(slot(browser)).toHaveAttribute("data-task-email", "window")

    await sendAndKeepComposer(screen, browser, "Where should I start?")
    await expectNoEmailInChat(screen, browser)
    await app.screenshot("task-email-window-after-send")

    const link = briefLink(screen)
    const label = (await link.getAttribute("aria-label"))!.replace(/^Open /, "")
    await expect(screen.getByRole("article", label)).toHaveCount(0)
    await link.click()
    await expect(screen.getByRole("region", label)).toBeVisible()
    await expectNoEmailInChat(screen, browser)
    await app.screenshot("task-email-window-brief-opened")

    await expectOneOpenHolds(seeded.sessionId)
  },
)

test(
  "the notification and the composer keep their places when the starting hint opens and closes",
  { timeout: 300_000 },
  async ({ app, screen, browser }) => {
    // The page clock runs in real time from the first page; a fast-forward
    // opens the two-minute starting hint without the wait.
    await browser.clock.install()
    await openAndFinishTour(app, screen, browser)
    await expect(notification(screen)).toBeVisible({ timeout: 15_000 })
    await expectEmailAtRest(browser)
    const before = await places(browser)
    expect(before.hint, "no hint before two minutes").toBeNull()

    await browser.clock.fastForward("02:00")
    const hint = screen.getByText(HINT_TITLE)
    await expect(hint).toBeVisible()
    const open = await expectSamePlaces(browser, before, "open")
    expect(open.cardBottom, "notification bottom above the hint (px)").toBeLessThanOrEqual(open.hint!)
    console.log(`tops before: card ${before.card}, composer ${before.composer}; hint open: card ${open.card}, composer ${open.composer}, hint ${open.hint}`)
    await app.screenshot("task-email-notification-hint-open")

    // A chat too short for both: centred, the notification would reach the
    // hint, so it moves up and clears it.
    await browser.setViewport({ width: 1440, height: 380 })
    await expect.poll(async () => (await places(browser)).composer, { intervals: [100], timeout: 5_000 }).toBeLessThan(before.composer)
    const short = await places(browser)
    const centredBottom = (short.chat + short.composer) / 2 + (short.cardBottom - short.card) / 2
    expect(centredBottom, "a centred notification would reach the hint (px)").toBeGreaterThan(short.hint!)
    expect(short.cardBottom, "notification bottom above the hint in a short chat (px)").toBeLessThanOrEqual(short.hint!)
    expect(short.card, "notification below the top of the chat (px)").toBeGreaterThanOrEqual(short.chat)
    console.log(`short chat: chat top ${short.chat}, card ${short.card}-${short.cardBottom}, centred bottom ${centredBottom}, hint ${short.hint}, composer ${short.composer}`)
    await app.screenshot("task-email-notification-hint-short")
    await browser.setViewport({ width: 1440, height: 900 })
    await expect.poll(async () => (await places(browser)).composer, { intervals: [100], timeout: 5_000 }).toBeCloseTo(before.composer, 0)

    await screen.getByRole("button", "Dismiss starting suggestion").click()
    await expect(hint).toHaveCount(0)
    const closed = await expectSamePlaces(browser, before, "closed")
    console.log(`hint closed: card ${closed.card}, composer ${closed.composer}`)
    await app.screenshot("task-email-notification-hint-closed")
  },
)
