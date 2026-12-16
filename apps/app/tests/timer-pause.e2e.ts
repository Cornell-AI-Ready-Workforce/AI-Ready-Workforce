import { test } from "@e2e-dev/web"
import { expect, type Locator } from "e2e"
import { append, MEMO, openFile, openHtmlSession } from "./support/html-formats"

// L743: the candidate pauses the timer. The paused page covers the workspace,
// which stays mounted and inert under it; the server clock stops; Resume
// returns to the workspace as it was. A pause saves the open draft first.
// Each test seeds its own post-tour session of the html-formats-demo sample,
// whose timer runs from the end of the tour. No model calls.
const CLOSE = "I will present these figures at Thursday’s review."
const CLOCK = /^\d{2}:\d{2}$/

async function secondsLeft(clock: Locator) {
  const [minutes, seconds] = (await clock.textContent())!.split(":").map(Number)
  return minutes * 60 + seconds
}

test("Pause timer covers the workspace with the paused page and the time left", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const pause = screen.getByRole("button", "Pause timer")
  await expect(pause).toBeEnabled({ timeout: 60_000 })

  await pause.click()
  const paused = screen.getByRole("dialog", "Paused")
  await paused.waitFor()
  await app.screenshot("timer-paused-page")

  await expect(paused.getByText(CLOCK)).toBeVisible()
  await expect(paused.getByText("Time left")).toBeVisible()
  await expect(paused.getByRole("button", "Resume")).toBeFocused()
  await expect(screen.getByRole("region", "Candidate workspace")).toHaveCount(0)
  await expect(screen.getByRole("button", "Submit")).toHaveCount(0)
  await expect(browser.locator('section[aria-label="Candidate workspace"]')).toHaveAttribute("inert", "")
})

test("the time left stays the same while the timer is paused, after a reload too", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const pause = screen.getByRole("button", "Pause timer")
  await expect(pause).toBeEnabled({ timeout: 60_000 })
  await pause.click()
  const clock = screen.getByRole("dialog", "Paused").getByText(CLOCK)
  await clock.waitFor()
  const atPause = await secondsLeft(clock)

  // Time must pass while paused for the check to mean anything.
  await new Promise((resolve) => setTimeout(resolve, 5_000))
  await browser.reload()
  await clock.waitFor({ timeout: 60_000 })

  expect(await secondsLeft(clock)).toBe(atPause)
})

test("Resume returns to the workspace with the open draft saved and the unsent message kept", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  await append(page.getByText(CLOSE), " Kept through the pause.")
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  await composer.fill("A question for after the pause")
  await screen.getByRole("button", "Pause timer").click()
  const paused = screen.getByRole("dialog", "Paused")
  const atPause = await secondsLeft(paused.getByText(CLOCK))

  await paused.getByRole("button", "Resume").click()
  await expect(paused).toBeHidden()
  const afterResume = await secondsLeft(screen.getByText(CLOCK))
  await app.screenshot("timer-resumed")

  await expect(page.getByText(`${CLOSE} Kept through the pause.`)).toBeVisible()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  await expect(composer).toHaveValue("A question for after the pause")
  await expect(screen.getByRole("button", "Pause timer")).toBeFocused()
  expect(afterResume).toBeLessThanOrEqual(atPause)
  expect(afterResume).toBeGreaterThan(atPause - 10)
})
