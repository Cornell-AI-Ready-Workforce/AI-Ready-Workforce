import { type Browser, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { artifactIdOf, latestRevision, MEMO, openFile, openHtmlSession, serveSourceBody, VP_EMAIL } from "./support/html-formats"

// L628 (DESIGN.md § Files, editing, and selection, architecture/workspace-formats.md): a document
// wider than its pane carries data-wide, and only then draws the 8 px
// sideways scroll bar. Two measurers set it: measureWidth in the source
// frame's bridge script and watchPageWidth on a document Output's page. Each
// measures with the attribute off, calls an overflow of 1 px a fit, and keeps
// the scroll position. Each test serves the stored body of one seeded file
// with wide content added (serveSourceBody); the API keeps the stored body.
// A source table scrolls in its own box, so the page test gets a wide block,
// and its own test checks a wide table: the page stays narrow, the table's
// box scrolls with the 8 px bar (WebKit), and the bridge gives the box a tab
// stop and a name.
//
// Where each check can fail: data-wide changes only ::-webkit-scrollbar
// rules, so it changes the page's size only where the engine draws a styled
// bar (WebKit, headed Chromium). Headless Chromium hides every scroll bar
// (Playwright's --hide-scrollbars), and Firefox ignores the rules. There only
// the data-wide on and off checks and the 1 px tolerance can fail. The bar
// sizes, the flicker check (0 records in 2 s), the scroll-kept check and the
// "fits once its bar is gone" case can fail only where a styled bar is drawn.
// That last case also needs a native bar narrower than about 5 px: a macOS
// overlay bar is 0 px, and with "always show scroll bars" (15 px) it passes
// without testing the rule to measure with the attribute off.
//
// So the webkit target, which runs headless, is the L628 gate. From apps/app,
// with the `make e2e` environment:
//   E2E_CROSS_BROWSER=1 npx e2e run --workers 1 --target webkit tests/document-scroll-bar.e2e.ts
// One check needs headed Chromium (add `--target web --headed`): WebKit keeps
// the frame document's scroll position through the measure even without the
// restore, so only there does the frame's scroll-kept check fail without it.
//
// WebKit draws the styled bar only because each measurer redraws the bars
// when the attribute comes on. A measure that stays wide does not redraw, and
// the bars must stay 8 px. When it goes off, the tall page keeps a scroll
// bar down its side: it must be the native bar.

type Action = "read" | "end" | "quiet"
// `changes` counts data-wide mutation records; `quiet` counts them while the
// probe waits (2 s for "quiet", three animation frames otherwise). `bar` is
// the sideways bar's height, `sideBar` the width of the bar down the side,
// and `native` the width of the engine's own bar.
// `table` reads the source's #e2e-wide-table, if any, after focusing it.
type TableGeometry = { scrollWidth: number; clientWidth: number; bar: number; focused: boolean }
type Geometry = { wide: boolean; changes: number; quiet: number; x: number; y: number; maxX: number; maxY: number; scrollWidth: number; bar: number; sideBar: number; native: number; table?: TableGeometry | null }

const FRAME_HEIGHT = 460

// A block of fixed width, so the frame's scrollWidth is a whole number and
// the 1 px tolerance has an exact edge.
const FRAME_WIDE = `<div style="width:1200px">${["Region", "Revenue", "Plan", "Gap", "Orders", "Returns", "Margin", "Owner"].join(" · ")}</div>`

// One-word cells keep their width at every pane width (L626), so the table
// is wider than the pane and its width does not change as the pane changes.
const OUTPUT_WORDS = ["Fulfilment", "Reconciliation", "Replenishment", "Merchandising", "Distribution", "Procurement", "Wholesale", "Forecasting", "Allocation", "Transportation"]
const OUTPUT_TABLE = [
  '<table><thead><tr data-id="e2e-w-head">',
  ...OUTPUT_WORDS.map((word, index) => `<th data-id="e2e-w-h${index}">${word}</th>`),
  '</tr></thead><tbody><tr data-id="e2e-w-row">',
  ...OUTPUT_WORDS.map((word, index) => `<td data-id="e2e-w-c${index}">${word.toLowerCase()}</td>`),
  "</tr></tbody></table>",
].join("")

// The same one-word cells in a source table: wider than the frame at every
// pane width, so the table scrolls in its own box.
const FRAME_TABLE = [
  '<table id="e2e-wide-table"><thead><tr>',
  ...OUTPUT_WORDS.map((word) => `<th>${word}</th>`),
  "</tr></thead><tbody><tr>",
  ...OUTPUT_WORDS.map((word) => `<td>${word.toLowerCase()}</td>`),
  "</tr></tbody></table>",
].join("")

// Runs in the source frame: the app cannot read the sandboxed frame, so the
// frame answers the parent's e2e:probe messages. The bridge drops both types.
const FRAME_PROBE = `(() => {
  const html = document.documentElement;
  let changes = 0;
  new MutationObserver((records) => { changes += records.length; }).observe(html, { attributes: true, attributeFilter: ["data-wide"] });
  const native = () => {
    const probe = document.createElement("div");
    probe.style.cssText = "position:absolute;left:0;top:0;width:100px;height:100px;overflow:scroll;visibility:hidden";
    document.body.append(probe);
    const size = probe.offsetWidth - probe.clientWidth;
    probe.remove();
    return size;
  };
  const readTable = () => {
    const table = document.getElementById("e2e-wide-table");
    if (!table) return null;
    table.focus();
    return { scrollWidth: table.scrollWidth, clientWidth: table.clientWidth, bar: table.offsetHeight - table.clientHeight - parseFloat(getComputedStyle(table).borderTopWidth), focused: document.activeElement === table };
  };
  const read = () => ({ wide: html.hasAttribute("data-wide"), changes, x: scrollX, y: scrollY, maxX: html.scrollWidth - html.clientWidth, maxY: html.scrollHeight - html.clientHeight, scrollWidth: html.scrollWidth, bar: innerHeight - html.clientHeight, sideBar: innerWidth - html.clientWidth, native: native(), table: readTable() });
  const frames = (count, then) => (count ? requestAnimationFrame(() => frames(count - 1, then)) : then());
  addEventListener("message", (event) => {
    const data = event.data;
    if (event.source !== parent || !data || data.type !== "e2e:probe") return;
    if (data.action === "end") scrollTo({ left: html.scrollWidth, top: html.scrollHeight, behavior: "instant" });
    const start = changes;
    const report = () => parent.postMessage({ type: "e2e:report", id: data.id, ...read(), quiet: changes - start }, "*");
    if (data.action === "quiet") setTimeout(report, 2000);
    else frames(3, report);
  });
})();`

function insertBefore(content: string, marker: string, html: string) {
  if (!content.includes(marker)) throw new Error(`the stored body has no ${marker}`)
  return content.replace(marker, `${html}${marker}`)
}

// True when the engine draws a ::-webkit-scrollbar rule at its size.
const drawsStyledBars = (browser: Browser) =>
  browser.evaluate(() => {
    const sheet = new CSSStyleSheet()
    sheet.replaceSync("#e2e-bar-probe::-webkit-scrollbar{width:8px;height:8px}")
    document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet]
    const probe = document.createElement("div")
    probe.id = "e2e-bar-probe"
    probe.style.cssText = "position:absolute;left:0;top:0;width:100px;height:100px;overflow:scroll;visibility:hidden"
    document.body.append(probe)
    const size = probe.offsetHeight - probe.clientHeight
    probe.remove()
    document.adoptedStyleSheets = document.adoptedStyleSheets.filter((item) => item !== sheet)
    return size === 8
  })

const probeFrame = (browser: Browser, action: Action) =>
  browser.evaluate(
    ({ title, action }) =>
      new Promise<Geometry>((resolve) => {
        const id = crypto.randomUUID()
        const listen = (event: MessageEvent) => {
          if (event.data?.type !== "e2e:report" || event.data.id !== id) return
          removeEventListener("message", listen)
          resolve(event.data as Geometry)
        }
        addEventListener("message", listen)
        document.querySelector<HTMLIFrameElement>(`iframe[title="${title}"]`)!.contentWindow!.postMessage({ type: "e2e:probe", id, action }, "*")
      }),
    { title: VP_EMAIL, action },
  )

// Sizes the frame element. `clientWidth` is the frame page's width with the
// attribute off; `delta` changes the current width instead.
const sizeFrame = (browser: Browser, size: { clientWidth?: number; native?: number; delta?: number }) =>
  browser.evaluate(
    ({ title, height, clientWidth, native, delta }) => {
      const frame = document.querySelector<HTMLIFrameElement>(`iframe[title="${title}"]`)!
      const borders = frame.offsetWidth - frame.clientWidth
      frame.style.height = `${height}px`
      if (clientWidth !== null) frame.style.width = `${clientWidth + native + borders}px`
      if (delta !== null) frame.style.width = `${frame.offsetWidth + delta}px`
      return true
    },
    { title: VP_EMAIL, height: FRAME_HEIGHT, clientWidth: size.clientWidth ?? null, native: size.native ?? 0, delta: size.delta ?? null },
  )

const probeHost = (browser: Browser, action: Action) =>
  browser.evaluate(
    (action) =>
      new Promise<Geometry>((resolve) => {
        const host = document.querySelector<HTMLElement>('[data-testid="output-page"]')!
        const page = window as unknown as { e2eHost?: Element; e2eChanges: number }
        if (page.e2eHost !== host) {
          page.e2eHost = host
          page.e2eChanges = 0
          new MutationObserver((records) => {
            page.e2eChanges += records.length
          }).observe(host, { attributes: true, attributeFilter: ["data-wide"] })
        }
        if (action === "end") host.scrollTo({ left: host.scrollWidth, top: host.scrollHeight, behavior: "instant" })
        const start = page.e2eChanges
        const style = getComputedStyle(host)
        const probe = document.createElement("div")
        probe.style.cssText = "position:absolute;left:0;top:0;width:100px;height:100px;overflow:scroll;visibility:hidden"
        document.body.append(probe)
        const native = probe.offsetWidth - probe.clientWidth
        probe.remove()
        const read = (): Geometry => ({
          wide: host.hasAttribute("data-wide"),
          changes: page.e2eChanges,
          quiet: page.e2eChanges - start,
          x: host.scrollLeft,
          y: host.scrollTop,
          maxX: host.scrollWidth - host.clientWidth,
          maxY: host.scrollHeight - host.clientHeight,
          scrollWidth: host.scrollWidth,
          bar: host.offsetHeight - host.clientHeight - parseFloat(style.borderTopWidth) - parseFloat(style.borderBottomWidth),
          sideBar: host.offsetWidth - host.clientWidth - parseFloat(style.borderLeftWidth) - parseFloat(style.borderRightWidth),
          native,
        })
        if (action === "quiet") {
          setTimeout(() => resolve(read()), 2000)
          return
        }
        let frames = 3
        const step = () => (frames-- ? requestAnimationFrame(step) : resolve(read()))
        step()
      }),
    action,
  )

// Sizes the page element, as sizeFrame does for the frame.
const sizeHost = (browser: Browser, size: { clientWidth?: number; native?: number; delta?: number }) =>
  browser.evaluate(
    ({ height, clientWidth, native, delta }) => {
      const host = document.querySelector<HTMLElement>('[data-testid="output-page"]')!
      const style = getComputedStyle(host)
      const borders = parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth)
      host.style.flex = "none"
      host.style.height = `${height}px`
      if (clientWidth !== null) host.style.width = `${clientWidth + native + borders}px`
      if (delta !== null) host.style.width = `${host.offsetWidth + delta}px`
      return true
    },
    { height: FRAME_HEIGHT, clientWidth: size.clientWidth ?? null, native: size.native ?? 0, delta: size.delta ?? null },
  )

test("a source document wider than its frame scrolls sideways with the 8 px bar, without flicker or scroll drift", { tags: ["html-formats", "cross-browser"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const artifactId = await artifactIdOf(app, browser, sessionId, VP_EMAIL)
  const stored = (await latestRevision(app, browser, sessionId, artifactId)).content
  await serveSourceBody(browser, artifactId, insertBefore(insertBefore(stored, "</main>", FRAME_WIDE), "</body>", `<script>${FRAME_PROBE}</script>`))
  await browser.reload()
  await openFile(screen, VP_EMAIL)
  const html = browser.frameLocator(`iframe[title="${VP_EMAIL}"]`).locator("html")
  await expect(html).toHaveAttribute("data-profile", "document")
  await sizeFrame(browser, {})

  // Wide: the attribute is set and the styled bar is drawn.
  await expect(html).toHaveAttribute("data-wide")
  const wide = await probeFrame(browser, "read")
  expect(wide.maxX).toBeGreaterThan(0)
  expect(wide.maxY).toBeGreaterThan(0)
  const styled = await drawsStyledBars(browser)
  if (styled) expect([wide.bar, wide.sideBar], "the styled bars are 8 px").toEqual([8, 8])
  await app.screenshot("scroll-bar-source-wide")

  // No flicker: the attribute does not change while nothing resizes.
  expect((await probeFrame(browser, "quiet")).quiet).toBe(0)

  // At the right and bottom edges, a 2 px narrower frame measures again and keeps the position.
  // A position above a new, smaller maximum takes that maximum: a chart is shorter on a narrower page.
  // Below 1 px is rounding: scroll positions are fractional at a device scale of 2, and the maximum is not.
  const end = await probeFrame(browser, "end")
  expect(end.maxX - end.x).toBeLessThan(1)
  await sizeFrame(browser, { delta: -2 })
  // A measure removes data-wide and sets it again: at least 2 records.
  let kept = end
  await expect.poll(async () => (kept = await probeFrame(browser, "read")).changes - end.changes, { message: "the narrower frame measured again" }).toBeGreaterThanOrEqual(2)
  if (styled) expect([kept.bar, kept.sideBar], "the styled bars stay 8 px after a measure that stays wide").toEqual([8, 8])
  expect(kept.maxX).toBeGreaterThan(end.maxX)
  expect(kept.wide).toBe(true)
  expect(Math.abs(kept.x - Math.min(end.x, kept.maxX))).toBeLessThan(1)
  expect(Math.abs(kept.y - Math.min(end.y, kept.maxY))).toBeLessThan(1)

  // Fits: an overflow of 1 px is within the tolerance.
  await sizeFrame(browser, { clientWidth: wide.scrollWidth - 1, native: wide.native })
  await expect(html).not.toHaveAttribute("data-wide")
  const tolerated = await probeFrame(browser, "read")
  expect(tolerated.maxX).toBe(1)
  expect(tolerated.sideBar, "the tall page's side bar is the native one").toBe(tolerated.native)

  // Fits: a page that fits once the bar of its own attribute is gone.
  await sizeFrame(browser, { clientWidth: wide.scrollWidth - 40, native: wide.native })
  await expect(html).toHaveAttribute("data-wide")
  if (styled) expect((await probeFrame(browser, "read")).bar, "the styled bar is drawn again").toBe(8)
  await sizeFrame(browser, { clientWidth: wide.scrollWidth + 3, native: wide.native })
  await expect(html).not.toHaveAttribute("data-wide")
  const fits = await probeFrame(browser, "quiet")
  expect(fits.quiet).toBe(0)
  expect([fits.bar, fits.sideBar], "no styled bar stays on the tall page").toEqual([0, fits.native])
  await app.screenshot("scroll-bar-source-fits")
})

test("a document Output wider than its page scrolls sideways with the 8 px bar, without flicker or scroll drift", { tags: ["html-formats", "cross-browser"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const artifactId = await artifactIdOf(app, browser, sessionId, MEMO)
  const stored = (await latestRevision(app, browser, sessionId, artifactId)).content
  await serveSourceBody(browser, artifactId, insertBefore(stored, "</main>", OUTPUT_TABLE))
  await browser.reload()
  const { page } = await openFile(screen, MEMO)
  await expect(page).toBeVisible()
  await sizeHost(browser, {})

  // Wide: the attribute is set and the styled bar is drawn.
  await expect(page).toHaveAttribute("data-wide")
  const wide = await probeHost(browser, "read")
  expect(wide.maxX).toBeGreaterThan(0)
  expect(wide.maxY).toBeGreaterThan(0)
  const styled = await drawsStyledBars(browser)
  if (styled) expect([wide.bar, wide.sideBar], "the styled bars are 8 px").toEqual([8, 8])
  await app.screenshot("scroll-bar-output-wide")

  // No flicker: the attribute does not change while nothing resizes.
  expect((await probeHost(browser, "quiet")).quiet).toBe(0)

  // At the right and bottom edges, a 2 px narrower page measures again and keeps the position.
  // A position above a new, smaller maximum takes that maximum: a chart is shorter on a narrower page.
  // Below 1 px is rounding: scroll positions are fractional at a device scale of 2, and the maximum is not.
  const end = await probeHost(browser, "end")
  expect(end.maxX - end.x).toBeLessThan(1)
  await sizeHost(browser, { delta: -2 })
  // A measure removes data-wide and sets it again: at least 2 records.
  let kept = end
  await expect.poll(async () => (kept = await probeHost(browser, "read")).changes - end.changes, { message: "the narrower page measured again" }).toBeGreaterThanOrEqual(2)
  if (styled) expect([kept.bar, kept.sideBar], "the styled bars stay 8 px after a measure that stays wide").toEqual([8, 8])
  expect(kept.maxX).toBeGreaterThan(end.maxX)
  expect(kept.wide).toBe(true)
  expect(Math.abs(kept.x - Math.min(end.x, kept.maxX))).toBeLessThan(1)
  expect(Math.abs(kept.y - Math.min(end.y, kept.maxY))).toBeLessThan(1)

  // Fits: a page that fits once the bar of its own attribute is gone. The
  // table's text widths are not whole pixels, so the 1 px edge is checked in
  // the source frame only.
  await sizeHost(browser, { clientWidth: wide.scrollWidth + 3, native: wide.native })
  await expect(page).not.toHaveAttribute("data-wide")
  const fits = await probeHost(browser, "quiet")
  expect(fits.quiet).toBe(0)
  expect([fits.bar, fits.sideBar], "no styled bar stays on the tall page").toEqual([0, fits.native])
  await app.screenshot("scroll-bar-output-fits")
})

test("a wide table in a source document scrolls in its own box with the 8 px bar and a tab stop, and the page stays narrow", { tags: ["html-formats", "cross-browser"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId } = await openHtmlSession(app, browser)
  const artifactId = await artifactIdOf(app, browser, sessionId, VP_EMAIL)
  const stored = (await latestRevision(app, browser, sessionId, artifactId)).content
  await serveSourceBody(browser, artifactId, insertBefore(insertBefore(stored, "</main>", FRAME_TABLE), "</body>", `<script>${FRAME_PROBE}</script>`))
  await browser.reload()
  await openFile(screen, VP_EMAIL)
  const frame = browser.frameLocator(`iframe[title="${VP_EMAIL}"]`)
  const html = frame.locator("html")
  await expect(html).toHaveAttribute("data-profile", "document")
  await sizeFrame(browser, {})

  // The bridge marks the box once the table runs past it; the page fits.
  const table = frame.locator("#e2e-wide-table")
  await expect(table).toHaveAttribute("tabindex", "0")
  await expect(table).toHaveAttribute("aria-label", "Scrollable table")
  await expect(html).not.toHaveAttribute("data-wide")
  const read = await probeFrame(browser, "read")
  expect(read.wide).toBe(false)
  expect(read.table!.scrollWidth).toBeGreaterThan(read.table!.clientWidth)
  expect(read.table!.focused, "the box takes focus").toBe(true)
  if (await drawsStyledBars(browser)) expect(read.table!.bar, "the styled bar is 8 px").toBe(8)
  await app.screenshot("scroll-bar-source-table")
})
