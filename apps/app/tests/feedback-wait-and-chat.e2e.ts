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
// chat test seeds a submitted session in the chat arm.
// The chat's history comes from a browser route, so no chat message reaches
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

// A synthetic, delivered history long enough to fill the chat window.
function cannedChat() {
  const messages = Array.from({ length: 10 }, (_, index) => ({
    id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, "0")}`,
    created_at: new Date(Date.UTC(2026, 0, 1, 12, index)).toISOString(),
    role: index % 2 === 0 ? "candidate" : "assistant",
    status: "delivered",
    text: index % 2 === 0
      ? `E2E question ${index / 2 + 1}: what could I try next time?`
      : `E2E reply ${(index + 1) / 2}. ${"This synthetic line fills the window so its height and scrolling can be measured. ".repeat(3)}`,
  }))
  return { available: true, opened: true, candidate_message_count: 5, candidate_message_limit: 40, messages, suggestion_chips: [] }
}

const chatGeometry = (browser: Browser) =>
  browser.evaluate(() => {
    let card = document.querySelector<HTMLElement>('[data-testid="report-overview"]')!
    while (card.parentElement && getComputedStyle(card.parentElement).display !== "grid") card = card.parentElement
    const chat = document.querySelector<HTMLElement>('aside[aria-label="Chat about your feedback"]')
    const list = chat?.querySelector<HTMLElement>('[aria-live="polite"]')?.parentElement ?? null
    const box = (element: HTMLElement) => {
      const { left, top, width, height, right, bottom } = element.getBoundingClientRect()
      return { left, top, width, height, right, bottom }
    }
    const cards = [...card.querySelectorAll<HTMLElement>('[data-slot="card"]')].map((element) => element.getBoundingClientRect().right)
    return {
      viewportWidth: document.documentElement.clientWidth,
      viewportHeight: document.documentElement.clientHeight,
      card: box(card),
      cardsRight: Math.max(...cards),
      chat: chat ? box(chat) : null,
      chatInReport: chat !== null && card.contains(chat),
      listOverflows: list ? list.scrollHeight > list.clientHeight : null,
    }
  })

// Moves the chat's messages to `top`, when one is given, and reads where they are.
const chatScroll = (browser: Browser, top: number | null) =>
  browser.evaluate((top: number | null) => {
    const list = document.querySelector('aside[aria-label="Chat about your feedback"] [aria-live="polite"]')!.parentElement!
    if (top !== null) list.scrollTop = top
    return list.scrollTop
  }, top)

const scrollPageTo = (browser: Browser, y: number) =>
  browser.evaluate((y: number) => {
    window.scrollTo(0, y)
    return window.scrollY
  }, y)

test("the feedback chat is open on load in the corner, clears the report cards and minimizes to a button", { timeout: 480_000 }, async ({ app, screen, browser }) => {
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

  // Owner pick 3A: the chat is open with the report.
  const window = screen.getByRole("complementary", "Chat about your feedback")
  await expect(window).toBeVisible()
  await expect(window.getByText(chat.messages[0].text)).toBeVisible()
  await scrollPageTo(browser, 0)

  // The report is centred. The chat sits 20 px from the right and bottom edges
  // and stops before the report's cards. From 1366 px down it covers only the
  // report frame's empty edge.
  for (const [width, height, chatHeight] of [[1673, 1000, 640], [1440, 900, 640], [1280, 800, 640], [1200, 900, 640], [1673, 600, 560], [1673, 480, 440]]) {
    await browser.setViewport({ width, height })
    const at = `at ${width} x ${height}`
    await expect.poll(async () => Math.round((await chatGeometry(browser)).chat!.height), { message: `chat height ${at}` }).toBe(chatHeight)
    const open = await chatGeometry(browser)
    expect(open.card.left, `centred ${at}`).toBeCloseTo((open.viewportWidth - open.card.width) / 2, 0)
    expect(open.viewportWidth - open.chat!.right, `right edge ${at}`).toBeCloseTo(20, 0)
    expect(open.viewportHeight - open.chat!.bottom, `bottom edge ${at}`).toBeCloseTo(20, 0)
    expect(open.chat!.left, `the chat clears the cards ${at}`).toBeGreaterThanOrEqual(open.cardsRight - 1)
    expect(open.listOverflows, `the message list scrolls ${at}`).toBe(true)
  }

  // Minimized: a button takes the window's corner and the report does not move.
  await browser.setViewport({ width: 1440, height: 900 })
  await scrollPageTo(browser, 0)
  const composer = window.getByRole("textbox", "Type a question")
  await composer.fill("E2E draft question")
  const before = await chatGeometry(browser)
  await app.screenshot("feedback-chat-open-1440x900")
  expect(await chatScroll(browser, 40), "the messages scrolled up from the end").toBe(40)
  await window.getByRole("button", "Minimize chat").click()
  await expect(window).toHaveCount(0)
  const openChat = screen.getByRole("button", "Chat about your feedback")
  await expect(openChat).toBeVisible()
  expect((await chatGeometry(browser)).card).toEqual(before.card)
  await app.screenshot("feedback-chat-minimized-1440x900")
  await openChat.click()
  await expect(window).toBeVisible()
  await expect(composer).toHaveValue("E2E draft question")
  expect(await chatScroll(browser, null), "the reading position after the chat opens again").toBe(40)

  // At 1160 px the chat sits in the report, with no minimize control.
  await browser.setViewport({ width: 1160, height: 900 })
  await expect.poll(async () => (await chatGeometry(browser)).chatInReport).toBe(true)
  await expect(window.getByRole("button", "Minimize chat")).toHaveCount(0)
  await app.screenshot("feedback-chat-1160x900")
})
