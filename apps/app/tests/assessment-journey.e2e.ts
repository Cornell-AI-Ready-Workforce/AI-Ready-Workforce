import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSeededSession, rateSelfAssessment, seedCandidateSession } from "./support/candidate-session"

// Runs on the single-attempt generator-smoke family the qa-stack bootstrap publishes in
// AIW Demo. Scoring uses the stack's smoke provider.
test(
  "a candidate completes an assessment and reads the scored feedback",
  { timeout: 180_000 },
  async ({ app, screen, browser }) => {
    const seeded = await seedCandidateSession(app.baseUrl, "post-tour", "ai_feedback", "examples/assessments/mint-manifests/generator-smoke/manifest.yaml")
    await openSeededSession(app, browser, seeded)
    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await composer.fill("Update decision_memo.md with the owner and next action for each queue case.")
    await composer.press("Enter")
    await expect(screen.getByText("Document · Updated")).toBeVisible()

    await screen.getByRole("button", "Submit").click()
    await expect(screen.getByRole("alertdialog", "Submit your deliverables?")).toBeVisible()
    await screen.getByRole("button", "Submit now").click()
    await rateSelfAssessment(screen, 120_000)

    // Candidate feedback appears once the score job finishes.
    await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 120_000 })
    await expect(screen.getByTestId("report-overview")).toContainText("/5 overall")
    await screen.getByRole("button", "Very").click()
    await screen.getByRole("button", "Submit").click()
    await expect(screen.getByRole("heading", "You’re all set")).toBeVisible()

  },
)
