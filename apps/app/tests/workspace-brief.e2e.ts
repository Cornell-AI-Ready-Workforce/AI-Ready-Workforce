import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { animationsEnded, openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { openHtmlSession } from "./support/html-formats"

// The left brief of the Cowork Workspace: the Task label (L742) and the
// Deliverables slots (L743). Each test seeds its own post-tour session; the
// seed links each deliverable slot to its AI draft. No model calls.

test("the left brief labels the task text Task", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const brief = screen.getByLabel("Task instructions")
  const label = brief.getByText("Task")
  const text = brief.getByText(/^Dana Ortiz, VP Sales, needs a read on Q3 regional sales/)
  await expect(text).toBeVisible({ timeout: 60_000 })
  const [labelBox, textBox] = [await label.boundingBox(), await text.boundingBox()]
  await app.screenshot("brief-task-label")

  await expect(label).toBeVisible()
  await expect(brief.getByText("Objective")).toHaveCount(0)
  expect(labelBox!.y + labelBox!.height).toBeLessThanOrEqual(textBox!.y)
})

test("each Deliverables slot shows its label over the name of the file linked to it", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const deliverables = screen.getByRole("region", "Deliverables")
  const memo = deliverables.getByRole("button", "Change the artifact for Memo")
  const reply = deliverables.getByRole("button", "Change the artifact for Reply email")
  const lines = [memo.getByText("Memo"), memo.getByText("q3-sales-memo.html"), reply.getByText("Reply email"), reply.getByText("reply-to-dana.html")]
  await expect(memo).toBeEnabled({ timeout: 60_000 })
  const [memoLabel, memoFile, replyLabel, replyFile] = await Promise.all(lines.map((line) => line.boundingBox()))
  await app.screenshot("brief-deliverables-two-lines")

  await expect(deliverables.getByRole("button")).toHaveCount(2)
  for (const line of lines) await expect(line).toBeVisible()
  expect(memoLabel!.y + memoLabel!.height).toBeLessThanOrEqual(memoFile!.y)
  expect(replyLabel!.y + replyLabel!.height).toBeLessThanOrEqual(replyFile!.y)
})

test("a Deliverables slot whose file has the slot's name shows the name once", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const deliverables = screen.getByRole("region", "Deliverables")
  const plan = deliverables.getByRole("button", "Change the artifact for Working Session Plan")
  const email = deliverables.getByRole("button", "Change the artifact for Follow-up email to Dana")
  await expect(plan).toBeEnabled({ timeout: 60_000 })
  await app.screenshot("brief-deliverables-one-line")

  await expect(plan).toHaveText("Working Session Plan")
  await expect(email).toHaveText("Follow-up email to Dana")
})

test("a Deliverables slot opens the linking dialog with the slot's file selected", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const reply = screen.getByRole("region", "Deliverables").getByRole("button", "Change the artifact for Reply email")
  await expect(reply).toBeEnabled({ timeout: 60_000 })

  await reply.click()
  const dialog = screen.getByRole("dialog", "Select the artifact to submit as your Reply email")
  await dialog.waitFor()
  await animationsEnded(browser)
  await app.screenshot("brief-deliverable-dialog")

  await expect(dialog.getByRole("radio")).toHaveCount(1)
  await expect(dialog.getByRole("radio", "reply-to-dana.html")).toBeChecked()
  await expect(dialog.getByRole("button", "Link")).toBeEnabled()
})
