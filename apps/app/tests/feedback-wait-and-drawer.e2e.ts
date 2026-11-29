import { test, type Browser } from "@e2e-dev/web"
import { expect } from "e2e"
import {
  openSeededSession,
  openSubmittedSession,
  rateSelfAssessment,
  seedCandidateSession,
} from "./support/candidate-session"
import { readWaitWatch, WAIT_HEADLINES, watchWaitCard } from "./support/feedback-wait-watch"

// Needs `make qa-stack`: the smoke provider scores a submitted session in
// seconds, with no model call. The wait test submits through the UI; the
// drawer test seeds a submitted session in the chat arm.
// The drawer's history comes from a browser route, so no chat message reaches
// a model. The 90 s and 120 s wait headlines and the stage-to-step mapping are
// covered in Vitest, not here.
const REPORT_TIMEOUT = 180_000

test("the report opens on its own, and a wait card, when it shows, has the stepper and no score", { timeout: 300_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(
    app.baseUrl,
    "post-tour",
    "ai_feedback",
    "examples/assessments/mint-manifests/deck-smoke/manifest.yaml",
  )
  await browser.setViewport({ width: 1673, height: 1000 })
  await watchWaitCard(browser)
  await openSeededSession(app, browser, seeded)
  await expect(screen.getByRole("button", "Submit")).toBeEnabled({ timeout: 60_000 })
  await screen.getByRole("button", "Submit").click()
  await screen.getByRole("button", "Submit now").click()
  await rateSelfAssessment(screen, REPORT_TIMEOUT)

  // No reload: the polling page swaps the wait card for the report.
  const report = screen.getByTestId("report-overview")
  const headline = screen.getByRole("heading", new RegExp(`^(${WAIT_HEADLINES.join("|")})$`))
  await expect(report).toBeVisible({ timeout: REPORT_TIMEOUT })
  await expect(report).toContainText("/5 overall")
  await expect(headline).toHaveCount(0)
  await app.screenshot("feedback-report-open")

  const watch = await readWaitWatch(browser)
  console.log(watch.renders > 0
    ? `wait card observed: yes (${watch.renders} frames checked)`
    : "wait card observed: no (the report was ready before the feedback page rendered)")
  expect(watch.stepperFaults, "wait-card states without three steps and one live step").toEqual([])
  expect(watch.scoreOnWaitCard, "a score on the wait card").toBe(false)
  expect(watch.confidenceOnWaitCard, "confidence text on the wait card").toBeNull()
  expect(watch.duplicateDurationOnWaitCard, "duplicate duration estimates on the wait card").toBe(false)
})

// A synthetic, delivered history long enough to fill the drawer.
function cannedChat() {
  const messages = Array.from({ length: 10 }, (_, index) => ({
    id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
    created_at: new Date(Date.UTC(2026, 0, 1, 12, index)).toISOString(),
    role: index % 2 === 0 ? "candidate" : "assistant",
    status: "delivered",
    text: index % 2 === 0
      ? `E2E question ${index / 2 + 1}: what could I try next time?`
      : `E2E reply ${(index + 1) / 2}. ${"This synthetic line fills the drawer so its height and scrolling can be measured. ".repeat(3)}`,
  }))
  return { available: true, opened: true, candidate_message_count: 5, candidate_message_limit: 40, messages, suggestion_chips: [] }
}

const drawerGeometry = (browser: Browser) =>
  browser.evaluate(() => {
    let card = document.querySelector<HTMLElement>('[data-testid="report-overview"]')!
    while (card.parentElement && getComputedStyle(card.parentElement).display !== "grid") card = card.parentElement
    const drawer = document.querySelector<HTMLElement>('aside[aria-label="Chat about your feedback"]')
    const list = drawer?.querySelector<HTMLElement>('[aria-live="polite"]') ?? null
    const box = (element: HTMLElement) => {
      const { left, top, width, height, right } = element.getBoundingClientRect()
      return { left, top, width, height, right }
    }
    return {
      viewportWidth: document.documentElement.clientWidth,
      card: box(card),
      drawer: drawer && getComputedStyle(drawer).display !== "none" ? box(drawer) : null,
      rightGap: drawer ? document.documentElement.clientWidth - drawer.getBoundingClientRect().right : null,
      listOverflows: list ? list.scrollHeight > list.clientHeight : null,
    }
  })

const scrollPageTo = (browser: Browser, y: number) =>
  browser.evaluate((y: number) => {
    window.scrollTo(0, y)
    return window.scrollY
  }, y)

test("the feedback chat drawer is open on load beside the centred report and sizes to the viewport", { timeout: 480_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "submitted", "ai_feedback_chat")
  // The history load the report's load makes answers with the canned transcript.
  const chat = cannedChat()
  await browser.route(/\/api\/candidate\/[^/]+\/feedback-chat$/, async (route) => {
    if (route.request.method === "GET") await route.fulfill({ status: 200, json: chat })
    else await route.continue()
  })
  await browser.setViewport({ width: 1673, height: 1000 })
  await openSubmittedSession(app, screen, browser, seeded, "feedback")
  await rateSelfAssessment(screen, REPORT_TIMEOUT)
  const report = screen.getByTestId("report-overview")
  await expect(report).toBeVisible({ timeout: REPORT_TIMEOUT })

  // Owner pick 3A: the drawer is open with the report, with no control to hide it.
  const drawer = screen.getByRole("complementary", "Chat about your feedback")
  await expect(drawer).toBeVisible()
  await expect(drawer.getByText(chat.messages[0].text)).toBeVisible()
  await scrollPageTo(browser, 0)

  // 1673 x 1000: the report stays centred; the drawer sits 32 px from the right
  // edge, its top on the report card's top.
  const open = await drawerGeometry(browser)
  expect(open.drawer).not.toBeNull()
  expect(open.card.left).toBeCloseTo((open.viewportWidth - open.card.width) / 2, 0)
  expect(open.drawer!.width).toBeGreaterThanOrEqual(300)
  expect(open.drawer!.width).toBeLessThanOrEqual(370)
  expect(open.rightGap).toBeCloseTo(32, 0)
  expect(open.drawer!.top).toBeCloseTo(open.card.top, 0)
  expect(open.drawer!.height).toBeGreaterThanOrEqual(460)
  expect(open.drawer!.height).toBeLessThanOrEqual(640)
  expect(open.listOverflows, "the message list scrolls inside the drawer").toBe(true)
  await app.screenshot("feedback-drawer-1673x1000")

  // Scrolled, the drawer sticks 16 px below the viewport top.
  expect(await scrollPageTo(browser, 700)).toBe(700)
  await expect.poll(async () => (await drawerGeometry(browser)).drawer!.top).toBeCloseTo(16, 0)
  await scrollPageTo(browser, 0)

  // Short viewports: at most 640 px or the viewport less 32 px, at least 460 px.
  for (const [height, expected] of [[700, 640], [600, 568], [480, 460]]) {
    await browser.setViewport({ width: 1673, height })
    await scrollPageTo(browser, 0)
    await expect.poll(async () => Math.round((await drawerGeometry(browser)).drawer!.height), { message: `drawer height at 1673 x ${height}` }).toBe(expected)
  }

  // 1200 x 900: the report card moves to a 32 px left gutter at 744 px wide.
  await browser.setViewport({ width: 1200, height: 900 })
  await scrollPageTo(browser, 0)
  await expect.poll(async () => Math.round((await drawerGeometry(browser)).card.left)).toBe(32)
  const narrow = await drawerGeometry(browser)
  expect(narrow.card.width).toBeCloseTo(744, 0)
  expect(narrow.rightGap).toBeCloseTo(32, 0)
  await app.screenshot("feedback-drawer-1200x900")
})
