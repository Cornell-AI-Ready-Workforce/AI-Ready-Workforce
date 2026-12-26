import { type Browser, test } from "@e2e-dev/web"
import { expect, type App, type Screen } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"
import { append, EMAIL, emailHeaders, latestRevision, openFile, openHtmlSession } from "./support/html-formats"

// L742: an email output's From named "[You]" shows as the sender line "me",
// with a person icon in the avatar; the stored From keeps "[You]". The
// Recovery Day v3 follow-up email is a draft from "[You]"; the html-formats-demo
// reply is a draft from Alex Rivera. Each test seeds its own post-tour
// session. No model calls.
const FOLLOW_UP = "Follow-up email to Dana"
const STORED_FROM = "[You] <you@meridianhomesupply.com>"
const TYPED_FROM = "[You] <alex.rivera@northwind.example>"
const SENDER = '[data-testid="output-page"] [data-aiw-render="me-from"]'
const FROM_FIELD = '[data-testid="output-page"] p[data-field="from"]'

async function openFollowUp(app: App, screen: Screen, browser: Browser) {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  return { sessionId: seeded.sessionId, ...(await openFile(screen, FOLLOW_UP)) }
}

// The open email's sender line, stored From and avatar, as the page draws them.
async function senderParts(browser: Browser) {
  const [header] = await emailHeaders(browser, "[data-file-view]")
  return {
    me: header.find((node) => node.drawn === "me-from"),
    from: header.find((node) => node.field === "from")!,
    avatar: header.find((node) => node.drawn === "avatar")!,
  }
}

const inEdit = (browser: Browser) =>
  browser.evaluate(() => document.querySelector('[data-testid="output-page"]')!.shadowRoot!.querySelector("[contenteditable]")?.getAttribute("data-id") ?? null)

test("an email draft from [You] shows me as its sender, with a person icon in the avatar", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { viewer } = await openFollowUp(app, screen, browser)
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  const { me, from, avatar } = await senderParts(browser)
  await app.screenshot("email-sender-me")

  expect(me).toMatchObject({ generated: '"me"', text: "" })
  expect(me!.display).not.toBe("none")
  expect(from).toMatchObject({ text: STORED_FROM, display: "none" })
  expect(avatar.icon).toContain("data:image/svg+xml")
})

test("a click on the me sender line starts no edit", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { viewer } = await openFollowUp(app, screen, browser)
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()

  await browser.locator(SENDER).click()

  expect(await inEdit(browser)).toBeNull()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
})

test("a save of an email draft from [You] keeps [You] as the stored From", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const { sessionId, viewer, artifactId } = await openFollowUp(app, screen, browser)
  await append(browser.locator('[data-testid="output-page"] p[data-field="subject"]'), " (revised)")
  await viewer.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
  await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
  const saved = await latestRevision(app, browser, sessionId, artifactId)
  const { me, from } = await senderParts(browser)

  expect(saved.content).toContain("SwiftSeal Recovery Day - proposed plan (revised)")
  expect(saved.content).toMatch(/<p data-field="from" data-id="from">\[You\] &lt;you@meridianhomesupply\.com&gt;<\/p>/)
  expect(me!.display).not.toBe("none")
  expect(from).toMatchObject({ text: STORED_FROM, display: "none" })
})

test("a From typed as [You] stays on screen as typed while its edit lasts", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  await openFile(screen, EMAIL)

  await browser.locator(FROM_FIELD).click()
  await browser.keyboard.press("ControlOrMeta+a")
  await browser.keyboard.type(TYPED_FROM)
  await app.screenshot("email-sender-typed-in-edit")
  const { me, from } = await senderParts(browser)

  expect(await inEdit(browser)).toBe("from")
  expect(from.text).toBe(TYPED_FROM)
  expect(from.display).not.toBe("none")
  expect(me?.display ?? "none").toBe("none")
})

test("a From typed as [You] shows as me once its edit ends", { tags: ["html-formats"], timeout: 180_000 }, async ({ app, screen, browser }) => {
  await openHtmlSession(app, browser)
  const { page } = await openFile(screen, EMAIL)
  await browser.locator(FROM_FIELD).click()
  await browser.keyboard.press("ControlOrMeta+a")
  await browser.keyboard.type(TYPED_FROM)

  await page.getByText("Hi Dana,").click()
  await expect.poll(() => inEdit(browser)).toBe("b1")
  await app.screenshot("email-sender-typed-after-edit")
  const { me, from, avatar } = await senderParts(browser)

  expect(me).toMatchObject({ generated: '"me"' })
  expect(me!.display).not.toBe("none")
  expect(from).toMatchObject({ text: TYPED_FROM, display: "none" })
  expect(avatar.icon).toContain("data:image/svg+xml")
})
