import { type Browser, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { artifactIdOf, DASHBOARD, openFile, openHtmlSession, selectLine, serveSourceBody, sourceBody, themeHex, VP_EMAIL } from "./support/html-formats"

// source_html_v1 sources of the html-formats-demo sample in their sandboxed
// frame (architecture/source-html-v1.md § Rendering, § Bridge). Each test
// seeds its own post-tour session. The smoke provider answers the one send.
const TITLE_LINE = "Northwind Outdoor · Q3 regional sales"
const UNAVAILABLE = "This source didn’t open, please reload."

test("a dashboard source runs its scripts in the sandboxed frame, follows the theme by message, and sends a selection to chat", { tags: ["html-formats", "cross-browser"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { viewer } = await openFile(screen, DASHBOARD)
  await expect(viewer.getByText("Source · read only")).toBeVisible()
  const element = browser.locator(`iframe[title="${DASHBOARD}"]`)
  await expect(element).toHaveAttribute("sandbox", "allow-scripts")
  const frame = browser.frameLocator(`iframe[title="${DASHBOARD}"]`)

  // Scripts run: the chart is drawn, and a period button redraws the figures.
  await expect(frame.getByRole("image", "Revenue and plan by region")).toBeVisible()
  await expect(frame.getByText("$7.65M")).toBeVisible()
  await frame.getByRole("button", "Aug").click()
  await expect(frame.getByText("$2.55M")).toBeVisible()
  const bar = frame.locator("#chart svg path").first()
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "light")
  await expect(bar).toHaveAttribute("style", `fill:${themeHex("light")["--chart-1"]}`)
  await app.screenshot("source-dashboard-light")

  // aiw:theme reaches the frame without a reload: the chosen period stays.
  await screen.getByRole("button", "Switch to dark theme").click()
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "dark")
  await expect(bar).toHaveAttribute("style", `fill:${themeHex("dark")["--chart-1"]}`)
  await expect(frame.getByRole("button", "Aug")).toHaveAttribute("aria-pressed", "true")
  await expect(frame.getByText("$2.55M")).toBeVisible()
  await app.screenshot("source-dashboard-dark")

  // A selection in the frame reaches the app over the bridge; the chip names the source title.
  await selectLine(browser, frame.getByRole("heading", TITLE_LINE))
  const added = browser.waitForResponse(/\/api\/candidate\/[^/]+\/workspace\/context$/)
  await screen.getByRole("button", "Add to chat").click()
  expect((await added).status).toBe(201)
  const chip = screen.getByRole("button", `Remove context from Q3 regional sales dashboard: ${TITLE_LINE}`)
  await expect(chip).toBeVisible()
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  await expect(composer).toBeFocused()

  const turn = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 120_000 })
  await composer.fill("What does this dashboard say about West?")
  await composer.press("Enter")
  const response = await turn
  expect(response.status).toBe(201)
  expect((await response.json<{ kind: string }>()).kind).toBe("assistant_message")
  await expect(screen.getByText("What does this dashboard say about West?")).toBeVisible()
  await expect(chip).toBeHidden()
  await app.screenshot("source-dashboard-sent")
})

// The fixture fails its bridge challenge only when its frame starts in the
// light theme: it navigates away, and the blocked navigation leaves no bridge.
const LIGHT_ONLY = sourceBody(
  "Forwarded: Q3 West",
  "<h1>Forwarded: Q3 West</h1><p>Opens in the dark theme only.</p>",
  'if (document.documentElement.getAttribute("data-theme") === "light") location.href = "https://aiw-e2e-exfil.example/frame";',
)

test("a source that fails its challenge shows the unavailable state, and Reload builds the frame again", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const files = screen.getByRole("complementary", "Files & activity")
  const row = files.getByRole("button", `Open ${VP_EMAIL}`)
  await expect(row).toBeEnabled({ timeout: 60_000 })
  const artifactId = (await row.getAttribute("id"))!.replace(/^workspace-artifact-/, "")
  const leaked: string[] = []
  await browser.route(/^https:\/\/aiw-e2e-exfil\.example\//, async (route) => {
    leaked.push(route.request.url)
    await route.fulfill({ status: 204 })
  })
  await serveSourceBody(browser, artifactId, LIGHT_ONLY)
  await browser.reload()
  const { viewer } = await openFile(screen, VP_EMAIL)

  // Two resets, then H20's state (each challenge allows 2 s after load).
  const unavailable = viewer.getByRole("status").filter({ hasText: UNAVAILABLE })
  await expect(unavailable).toBeVisible({ timeout: 30_000 })
  await expect(browser.locator(`iframe[title="${VP_EMAIL}"]`)).toHaveCount(0)
  await app.screenshot("source-unavailable")

  // Reload builds a new frame with a new count: it fails two resets again.
  const reloadedAt = Date.now()
  await unavailable.getByRole("button", "Reload").click()
  await expect(browser.locator(`iframe[title="${VP_EMAIL}"]`)).toHaveCount(1)
  await expect(unavailable).toBeVisible({ timeout: 30_000 })
  expect(Date.now() - reloadedAt).toBeGreaterThanOrEqual(4_000)

  // In the dark theme a Reload opens it; the rest of the workspace stayed as it was.
  await screen.getByRole("button", "Switch to dark theme").click()
  await unavailable.getByRole("button", "Reload").click()
  const frame = browser.frameLocator(`iframe[title="${VP_EMAIL}"]`)
  await expect(frame.getByRole("heading", "Forwarded: Q3 West")).toBeVisible()
  await expect(viewer.getByRole("heading", VP_EMAIL)).toBeVisible()
  await expect(unavailable).toHaveCount(0)
  expect(leaked).toEqual([])
  await app.screenshot("source-reloaded")
})

// Finding 1 of the format e2e batch: this fixture passes its challenge (the app
// sends aiw:theme only after aiw:ready), then navigates away, on every load in
// the light theme. Each such load is a failed attempt, so the count reaches H20.
const ANSWERS_THEN_NAVIGATES = sourceBody(
  "Forwarded: Q3 West",
  "<h1>Forwarded: Q3 West</h1><p>Stays open in the dark theme only.</p>",
  `addEventListener("message", (event) => {
  if (event.source !== parent || !event.data || event.data.type !== "aiw:theme") return;
  parent.postMessage({ type: "e2e:answered" }, "*");
  if (event.data.theme === "light") location.href = "https://aiw-e2e-exfil.example/frame";
});`,
)

const answered = (browser: Browser) => browser.evaluate(() => (window as unknown as { e2eAnswered?: number }).e2eAnswered ?? 0)

test("a source that answers its challenge and then navigates reaches the unavailable state, and Reload builds the frame again", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const leaked: string[] = []
  await browser.route(/^https:\/\/aiw-e2e-exfil\.example\//, async (route) => {
    leaked.push(route.request.url)
    await route.fulfill({ status: 204 })
  })
  await serveSourceBody(browser, await artifactIdOf(app, browser, sessionId, VP_EMAIL), ANSWERS_THEN_NAVIGATES)
  await browser.reload()
  await browser.evaluate(() => {
    const page = window as unknown as { e2eAnswered: number }
    page.e2eAnswered = 0
    window.addEventListener("message", (event) => {
      if ((event.data as { type?: unknown } | null)?.type === "e2e:answered") page.e2eAnswered += 1
    })
    return true
  })
  const { viewer } = await openFile(screen, VP_EMAIL)

  // Each reset answers again, so a count that an answer cleared would never end.
  const unavailable = viewer.getByRole("status").filter({ hasText: UNAVAILABLE })
  await expect(unavailable).toBeVisible({ timeout: 30_000 })
  expect(await answered(browser)).toBeGreaterThanOrEqual(3)
  await app.screenshot("source-answered-then-unavailable")

  // Reload starts the count again: the frame answers and fails until H20 once more.
  const before = await answered(browser)
  await unavailable.getByRole("button", "Reload").click()
  await expect(browser.locator(`iframe[title="${VP_EMAIL}"]`)).toHaveCount(1)
  await expect(unavailable).toBeVisible({ timeout: 30_000 })
  expect(await answered(browser) - before).toBeGreaterThanOrEqual(3)

  // In the dark theme the source does not navigate: Reload opens it and it stays open.
  await screen.getByRole("button", "Switch to dark theme").click()
  await unavailable.getByRole("button", "Reload").click()
  const frame = browser.frameLocator(`iframe[title="${VP_EMAIL}"]`)
  await expect(frame.getByRole("heading", "Forwarded: Q3 West")).toBeVisible()
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "dark")
  await expect(unavailable).toHaveCount(0)
  expect(leaked).toEqual([])
  await app.screenshot("source-answered-reloaded")
})
