import { test, type Browser } from "@e2e-dev/web"
import { expect, type Screen } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs `make qa-stack`; the seed publishes the Recovery Day v3 pack. L741: a
// Files row shows its name on one line. A name wider than the panel shows its
// start, "…", then the last word, or the last 12 characters when the name has
// no space or that word is over 20 characters.
const ELLIPSIS = "…"

const keptEnd = (name: string) => {
  const word = name.includes(" ") ? name.slice(name.lastIndexOf(" ") + 1) : ""
  return word && word.length <= 20 ? word : name.slice(-12)
}

// Each row's name line: its full name, the text it shows, its line count and
// whether the line or its button overflows.
const readRows = (browser: Browser) =>
  browser.evaluate(() =>
    [...document.querySelectorAll('aside[aria-label="Files & activity"] button[aria-label^="Open "] [title]')].map((line) => {
      const range = document.createRange()
      range.selectNodeContents(line)
      const button = line.closest("button")!
      return {
        label: button.getAttribute("aria-label"),
        full: line.getAttribute("title")!,
        shown: line.textContent!,
        lines: new Set([...range.getClientRects()].map((rect) => Math.round(rect.top))).size,
        overflow: line.scrollWidth > line.clientWidth || button.scrollWidth > button.clientWidth,
      }
    }),
  )

// Drags the Files panel's left edge until the panel is about `width` px wide.
const dragFilesTo = async (screen: Screen, browser: Browser, width: number) => {
  const handle = (await screen.getByRole("separator", "Resize conversation and files").boundingBox())!
  const files = (await screen.getByRole("complementary", "Files & activity").boundingBox())!
  const x = handle.x + handle.width / 2
  const y = handle.y + handle.height / 2
  await browser.mouse.move(x, y)
  await browser.mouse.down()
  await browser.mouse.move(x + (files.width - width) / 2, y)
  await browser.mouse.move(x + files.width - width, y)
  await browser.mouse.up()
}

test("a Files row keeps its name on one line, cut in the middle at a word, and the cut follows the panel width", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const files = screen.getByRole("complementary", "Files & activity")
  const rows = files.getByRole("button", /^Open /)
  await expect(rows.first()).toBeEnabled({ timeout: 60_000 })

  await dragFilesTo(screen, browser, 200)
  await expect.poll(async () => (await files.boundingBox())!.width, { timeout: 10_000 }).toBeLessThan(240)
  await app.screenshot("files-narrow")
  const narrow = await readRows(browser)
  await dragFilesTo(screen, browser, 640)
  await expect.poll(async () => (await files.boundingBox())!.width, { timeout: 10_000 }).toBeGreaterThan(600)
  await app.screenshot("files-wide")
  const wide = await readRows(browser)

  const cut = narrow.filter((row) => row.shown !== row.full)
  expect(cut.length).toBeGreaterThan(0)
  for (const row of cut) {
    const start = row.shown.slice(0, row.shown.indexOf(ELLIPSIS))
    expect(row.shown.endsWith(ELLIPSIS + keptEnd(row.full))).toBe(true)
    expect(row.full.startsWith(start) && !/[\s-]$/.test(start)).toBe(true)
  }
  for (const row of [...narrow, ...wide]) {
    expect(row.label).toBe(`Open ${row.full}`)
    expect(row.lines).toBe(1)
    expect(row.overflow).toBe(false)
  }
  expect(wide.map((row) => row.shown)).toEqual(wide.map((row) => row.full))
})
