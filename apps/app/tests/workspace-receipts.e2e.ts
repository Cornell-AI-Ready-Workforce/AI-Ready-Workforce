import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs the API on :8881 (or AIW_API_BASE_URL) with a real model provider: a
// receipt exists only after the AI Assistant writes a file, so this test sends
// one or two chat messages to the live model. It is tagged `live`: run it on
// purpose, not in the default run (`--exclude-tag live`). It skips when the API
// reports the smoke provider (GET /v1/meta/model-options, model_provider).
const API_BASE_URL = process.env.AIW_API_BASE_URL ?? "http://127.0.0.1:8881"
const MARKER = "E2E receipt check."
const RECEIPT_WIDTH = 280

test("a change receipt is 280 px wide with a one-line title and opens its file", { tags: ["live"], timeout: 600_000 }, async ({ app, screen, browser }) => {
  const options = (await (await fetch(`${API_BASE_URL}/v1/meta/model-options`)).json()) as { model_provider: string }
  test.skip(options.model_provider === "smoke", "The API runs the smoke model provider, which writes no files, so no receipt can appear.")

  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const files = screen.getByRole("complementary", "Files & activity")
  const output = files.getByRole("button", /^Open /).filter({ hasText: /Revision \d+/ }).first()
  await expect(output).toBeEnabled({ timeout: 60_000 })
  const fileName = (await output.getAttribute("aria-label"))!.replace(/^Open /, "")

  // Ask for one exact edit. The assistant may ask first, so confirm once when
  // its turn ends without a change.
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  const receipts = screen.getByRole("article", "Changes")
  const turnState = () =>
    browser.evaluate(() => {
      if (document.querySelector('article[aria-label="Changes"]')) return "receipt"
      return document.querySelector('button[aria-label="Stop"]') ? "busy" : "idle"
    })
  const askAndWait = async (text: string) => {
    await composer.fill(text)
    await screen.getByRole("button", "Send message").click()
    await expect.poll(turnState, { timeout: 30_000 }).not.toBe("idle")
    await expect.poll(turnState, { timeout: 240_000, intervals: [2_000] }).not.toBe("busy")
  }
  await askAndWait(`In ${fileName}, add this exact line at the end: "${MARKER}" Make the edit now without asking me anything.`)
  if ((await turnState()) !== "receipt") await askAndWait(`Yes. Add the line "${MARKER}" to the end of ${fileName} now.`)
  await expect(receipts.first()).toBeVisible()

  const receipt = receipts.first().getByRole("button", /^Open /).first()
  await expect(receipt).toBeVisible()
  const geometry = await browser.evaluate(() => {
    const button = document.querySelector<HTMLElement>('article[aria-label="Changes"] button[aria-label^="Open "]')!
    const title = button.querySelector<HTMLElement>("span[title]")!
    const meta = title.nextElementSibling as HTMLElement
    const style = getComputedStyle(title)
    return {
      width: button.getBoundingClientRect().width,
      column: button.closest("article")!.getBoundingClientRect().width,
      label: button.getAttribute("aria-label"),
      fullName: title.getAttribute("title"),
      titleHeight: title.getBoundingClientRect().height,
      lineHeight: parseFloat(style.lineHeight),
      whiteSpace: style.whiteSpace,
      textOverflow: style.textOverflow,
      overflow: style.overflow,
      meta: meta.textContent,
    }
  })
  expect(geometry.width).toBeCloseTo(Math.min(RECEIPT_WIDTH, geometry.column), 0)
  expect(geometry.titleHeight, "title height (one line)").toBeLessThanOrEqual(geometry.lineHeight + 0.5)
  expect([geometry.whiteSpace, geometry.textOverflow, geometry.overflow]).toEqual(["nowrap", "ellipsis", "hidden"])
  expect(geometry.label).toBe(`Open ${geometry.fullName}`)
  expect(geometry.meta).toMatch(/ · (Updated|Created)$/)
  await app.screenshot("workspace-receipt")

  // The receipt opens its file in the viewer.
  await receipt.click()
  const named = new RegExp(geometry.fullName!.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))
  await expect(screen.getByRole("region", named).getByRole("heading", named)).toBeVisible()
})
