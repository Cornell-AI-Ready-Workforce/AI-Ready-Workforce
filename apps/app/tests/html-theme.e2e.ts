import { type Browser, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { DASHBOARD, DECK, MEMO, openFile, openHtmlSession, themeHex, themeTokens } from "./support/html-formats"

// H10: outputs and sources take their colours from the app's token values for
// the current theme; stored HTML carries none. Each test seeds its own session.

// Computed colours on the open output page: its page, body text, section
// heading, header logo, table rule and the first drawn chart series. The
// sample's look has no house style, so its section headings keep the body text
// colour (architecture/document-looks.md § House style) and the logo carries
// the accent.
const memoColours = (browser: Browser) =>
  browser.evaluate(() => {
    const host = document.querySelector<HTMLElement>('[data-testid="output-page"]')!
    const root = host.shadowRoot!
    const style = (selector: string) => getComputedStyle(root.querySelector(selector)!)
    return {
      page: getComputedStyle(host).backgroundColor,
      text: style('p[data-id="m-p-sum"]').color,
      heading: style('h2[data-id="m-h-sum"]').color,
      accent: style("main[data-doc] > header figure > svg").fill,
      rule: style('td[data-id="m-a-r1c1"]').borderBottomColor,
      chart: style(".aiw-chart-fill-1").fill,
    }
  })

// The deck's title slide: a filled surface and the text on it.
const titleSlideColours = (browser: Browser) =>
  browser.evaluate(() => {
    const root = document.querySelector('[data-testid="output-page"]')!.shadowRoot!
    return {
      fill: getComputedStyle(root.querySelector('section[data-slide="1"]')!).backgroundColor,
      text: getComputedStyle(root.querySelector('h1[data-id="s1-title"]')!).color,
    }
  })

test("the light and dark themes draw documents, charts and sources with their tokens", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  for (const theme of ["light", "dark"] as const) {
    if (theme === "dark") await screen.getByRole("button", "Switch to dark theme").click()
    const tokens = themeTokens(theme)
    await openFile(screen, MEMO)
    await expect.poll(() => memoColours(browser)).toEqual({
      page: tokens["--doc-bg"],
      text: tokens["--doc-fg"],
      heading: tokens["--doc-fg"],
      accent: tokens["--doc-accent"],
      rule: tokens["--doc-rule"],
      chart: tokens["--chart-1"],
    })
    await app.screenshot(`theme-memo-${theme}`)

    await openFile(screen, DECK)
    await expect.poll(() => titleSlideColours(browser)).toEqual({ fill: tokens["--doc-accent-fill"], text: tokens["--doc-on-accent"] })
    await app.screenshot(`theme-deck-${theme}`)

    // A source reads the same tokens in its frame and draws with them.
    await openFile(screen, DASHBOARD)
    const frame = browser.frameLocator(`iframe[title="${DASHBOARD}"]`)
    await expect(frame.locator("html")).toHaveAttribute("data-theme", theme)
    await expect(frame.locator("#chart svg path").first()).toHaveAttribute("style", `fill:${themeHex(theme)["--chart-1"]}`)
    await app.screenshot(`theme-source-${theme}`)
  }
})
