import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { rateSelfAssessment } from "./support/candidate-session"
import { append, EMAIL, MEMO, openFile, openHtmlSession } from "./support/html-formats"

// Submission with the two output_html_v1 deliverables of the html-formats-demo
// sample (Memo, Reply email), then the employer report's Markdown of each.
// The smoke provider scores the submission. No model calls.
const REPO_ROOT = fileURLToPath(new URL("../../../", import.meta.url))
const MEMO_MARK = "Revised West: $1.42M, 11.3% under plan."
const EMAIL_MARK = "The memo has the corrected West figure."

type ReportSummary = { outputs: number; markdownMatches: number; marksFound: number }

// The Python reader uses the seed helper's local env and authentication; only counts come back.
function readEmployerReport(sessionId: string, marks: string[]): Promise<ReportSummary> {
  return new Promise((resolve, reject) => {
    execFile("uv", ["run", "--no-sync", "python", "apps/app/tests/support/output_report_readback.py", sessionId, JSON.stringify(marks)],
      { cwd: REPO_ROOT, timeout: 120_000 }, (error, stdout, stderr) => {
        if (error) reject(new Error(stderr.trim().split("\n").at(-1) || "Output report readback failed."))
        else resolve(JSON.parse(stdout) as ReportSummary)
      })
  })
}

test("a candidate submits the output deliverables, and the employer report carries each one's Markdown", { tags: ["html-formats", "evidence"], timeout: 420_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const memo = await openFile(screen, MEMO)
  await append(memo.page.getByText("I will present these figures at Thursday’s review."), ` ${MEMO_MARK}`)
  await memo.viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(memo.viewer.getByText("Saved · revision 2")).toBeVisible()

  const email = await openFile(screen, EMAIL)
  await append(email.page.getByText("I will walk through the figures at Thursday’s review."), ` ${EMAIL_MARK}`)
  await email.viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(email.viewer.getByText("Saved · revision 2")).toBeVisible()
  await app.screenshot("output-submission-ready")

  await screen.getByRole("button", "Submit").click()
  await expect(screen.getByRole("alertdialog", "Submit your deliverables?")).toBeVisible()
  await screen.getByRole("button", "Submit now").click()
  await rateSelfAssessment(screen, 120_000)
  await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 120_000 })
  await app.screenshot("output-submission-feedback")

  expect(await readEmployerReport(sessionId, [MEMO_MARK, EMAIL_MARK])).toEqual({ outputs: 2, markdownMatches: 2, marksFound: 2 })
})
