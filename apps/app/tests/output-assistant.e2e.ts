import { type Browser, test } from "@e2e-dev/web"
import { type App, expect, type Locator, type Screen } from "e2e"
import { artifactIdOf, latestRevision, MEMO, openFile, openHtmlSession, selectLine } from "./support/html-formats"

// The AI Assistant on output_html_v1 files of the html-formats-demo sample,
// answered by the stack's smoke provider: a chip's element gains the marker
// sentence, and "create <path>.html" writes an empty file (H30). Each test
// seeds its own post-tour session.
const SMOKE_EDIT = "Smoke-provider draft update."
const NORTH = "North beat plan by 7% on strong camping demand."
const CLOSE = "I will present these figures at Thursday’s review."

// Selects one line of the memo, adds it to the chat, and sends the request;
// answers the turn's response body.
async function askAbout(screen: Screen, browser: Browser, element: Locator, request: string) {
  await selectLine(browser, element)
  await screen.getByRole("toolbar", "Selection").getByRole("button", "Add to chat").click()
  await expect(screen.getByRole("button", /^Remove context from Q3 regional sales memo: /)).toBeVisible()
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  const turn = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 120_000 })
  await composer.fill(request)
  await composer.press("Enter")
  const response = await turn
  expect(response.status).toBe(201)
  return response.json<{ kind: string; outcome?: string; changeset?: { status: string } }>()
}

async function memoRevision(app: App, browser: Browser, sessionId: string) {
  return latestRevision(app, browser, sessionId, await artifactIdOf(app, browser, sessionId, MEMO))
}

test("the Assistant edits the selected memo element in place", { tags: ["html-formats", "assistant"], timeout: 240_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)
  const north = page.getByRole("listitem").filter({ hasText: "North beat plan" })
  await askAbout(screen, browser, north, "Update this bullet to name the dashboard.")
  await expect(north).toHaveText(`${NORTH} ${SMOKE_EDIT}`)
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  // Only the chip's element changed.
  await expect(page.getByText(CLOSE)).toBeVisible()
  const saved = await memoRevision(app, browser, sessionId)
  expect(saved.content.split(SMOKE_EDIT)).toHaveLength(2)
  await app.screenshot("assistant-memo-edit")
})

test("a new .html file the Assistant creates is output HTML from the document template (H30)", { tags: ["html-formats", "assistant"], timeout: 240_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  await expect(composer).toBeEnabled({ timeout: 60_000 })
  const turn = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 120_000 })
  await composer.fill("Create summary.html for the leadership notes.")
  await composer.press("Enter")
  expect((await turn).status).toBe(201)

  const { viewer, page, artifactId } = await openFile(screen, "summary.html")
  await expect(viewer.getByRole("button", "History")).toHaveAttribute("aria-pressed", "false")
  await expect(page).toBeVisible()
  const created = await latestRevision(app, browser, sessionId, artifactId)
  expect(created.metadata?.content_mode).toBe("output_html_v1")
  expect(created.content).toContain('data-profile="document"')

  // The template's empty heading takes typing like any output element.
  await browser.locator('[data-testid="output-page"] h1[data-id]').click()
  await browser.keyboard.type("Leadership notes")
  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  await expect(page.getByRole("heading", "Leadership notes")).toBeVisible()
  await app.screenshot("assistant-created-output")
})

test("a refused Assistant edit of a chart cell shows the rule's message, and a retry on a text element lands", { tags: ["html-formats", "assistant"], timeout: 300_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const { viewer, page } = await openFile(screen, MEMO)

  // The marker sentence makes the cell's value text: the patch fails chart_value on every try.
  const west = page.getByRole("figure", "Q3 revenue by region ($M)").getByRole("cell", "1.25")
  const refused = await askAbout(screen, browser, west, "Update this value.")
  expect(refused.changeset?.status).not.toBe("applied")
  await expect(screen.getByText("A chart cell holds a number, such as 1.2 or $1,250. Edit the cell and try again.")).toBeVisible()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  await expect(west).toBeVisible()
  expect((await memoRevision(app, browser, sessionId)).revision_number).toBe(1)
  await app.screenshot("assistant-chart-refused")

  const close = page.getByText(CLOSE)
  await askAbout(screen, browser, close, "Update this sentence to name the date.")
  await expect(page.getByText(`${CLOSE} ${SMOKE_EDIT}`)).toBeVisible()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  await expect(west).toBeVisible()
})
