import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSubmittedSession, rateSelfAssessment, seedCandidateSession } from "./support/candidate-session"

// L282 on both between-task pages: treatment feedback and control reflection.
// Needs the stack's two-task QA family (the default AIW_QA_FAMILY_MANIFEST);
// a one-task family shows no Begin Task 2.
const PAGE_TIMEOUT = 180_000
const DID_WELL_GAP = "Write at least 100 characters in “What you did well”."
const IMPROVE_NEXT_GAP = "Write at least 100 characters in “What to improve next”."
const QUESTION_GAP = "Answer the question about the feedback."
// 107 characters: over the 100-character minimum.
const REFLECTION = "I asked the assistant for a first draft, then checked each claim against the source files before I used it."

const ARMS = [
  { condition: "ai_feedback", page: "feedback" },
  { condition: "self_reflection", page: "reflection" },
] as const

for (const arm of ARMS) {
  test(`Begin Task 2 lists each gap, then opens Task 2 when none remain (${arm.condition})`, { timeout: 480_000 }, async ({ app, screen, browser }) => {
    const seeded = await seedCandidateSession(app.baseUrl, "submitted", arm.condition)
    await openSubmittedSession(app, screen, browser, seeded, arm.page)
    await rateSelfAssessment(screen, PAGE_TIMEOUT)
    const begin = screen.getByRole("button", "Begin Task 2")
    await expect(begin).toBeVisible({ timeout: PAGE_TIMEOUT })
    await expect(begin).toBeEnabled()
    const pageUrl = await browser.url()

    // The server renders the button, so a press can land before React hydrates
    // and do nothing. A press with gaps records nothing, so it repeats until the list shows.
    const gaps = screen.getByRole("alert").filter({ hasText: "To begin Task 2:" })
    await expect.poll(async () => {
      await begin.click()
      return gaps.isVisible()
    }, { timeout: 30_000, intervals: [1000] }).toBe(true)
    await expect(gaps.getByRole("listitem")).toHaveText([DID_WELL_GAP, IMPROVE_NEXT_GAP, QUESTION_GAP])
    await expect(screen.getByText("Required.")).toHaveCount(2)
    // The question's inline error and its list item.
    await expect(screen.getByText(QUESTION_GAP)).toHaveCount(2)
    const didWell = screen.getByRole("textbox", "What you did well")
    await expect(didWell).toBeFocused()
    expect(await browser.url()).toBe(pageUrl)
    await app.screenshot(`begin-task-2-gaps-${arm.page}`)

    await didWell.fill(REFLECTION)
    await expect(gaps.getByRole("listitem")).toHaveText([IMPROVE_NEXT_GAP, QUESTION_GAP])

    await screen.getByRole("textbox", "What to improve next").fill(REFLECTION)
    await screen.getByRole("button", "Very").click()
    await expect(gaps).toBeHidden()
    // Task 2 launches only after the reflection and the answer save.
    await begin.click()
    await expect(browser).toHaveURL(new RegExp(`/session/(?!${seeded.sessionId})[^/?]+`), { timeout: 60_000 })
  })
}
