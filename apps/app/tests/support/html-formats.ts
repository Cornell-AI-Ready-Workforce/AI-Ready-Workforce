import { randomUUID } from "node:crypto"
import type { Browser } from "@e2e-dev/web"
import { expect, type App, type Locator, type Screen } from "e2e"
import { docTokenDeclarations } from "../../components/candidate/cowork/doc-theme-tokens"
import { openSeededSession, seedCandidateSession, type SeedState } from "./candidate-session"

// Shared by the output_html_v1 and source_html_v1 journeys. Each test seeds its
// own session of the opt-in html-formats-demo sample (H11); the seeder
// imports it into the scenario library and assigns it. No live model: the
// stack runs the smoke provider.
const HTML_FORMATS_MANIFEST = "examples/assessments/mint-manifests/html-formats-demo/manifest.yaml"

export const MEMO = "q3-sales-memo.html"
export const EMAIL = "reply-to-dana.html"
export const DECK = "q3-review-deck.html"
export const DASHBOARD = "q3-regional-dashboard.html"
export const VP_EMAIL = "fwd-q3-west-from-dana.html"

export async function openHtmlSession(app: App, browser: Browser, state: SeedState = "post-tour") {
  const seeded = await seedCandidateSession(app.baseUrl, state, "ai_feedback", HTML_FORMATS_MANIFEST)
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  return seeded
}

// Opens a file from its Files row; the row's id carries the artifact id.
export async function openFile(screen: Screen, title: string) {
  const row = screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${title}`)
  await expect(row).toBeEnabled({ timeout: 60_000 })
  const artifactId = (await row.getAttribute("id"))!.replace(/^workspace-artifact-/, "")
  await row.click()
  const viewer = screen.getByTestId("cowork-file-viewer")
  await expect(viewer.getByRole("heading", title, { level: 2 })).toBeVisible()
  return { viewer, artifactId, page: viewer.getByTestId("output-page") }
}

// Puts the caret at the end of a one-line text element: a click at the right
// end of its box. End does not move the caret on macOS.
export async function caretAtEnd(element: Locator) {
  await element.scrollIntoView()
  const box = await element.boundingBox()
  if (!box) throw new Error("the element has no box on the page")
  await element.click({ position: { x: box.width - 2, y: box.height / 2 } })
}

// Types at the end of a one-line text element on the page.
export async function append(element: Locator, text: string) {
  await caretAtEnd(element)
  await element.pressSequentially(text)
}

// A drag from the element's left edge to its right edge selects its one line of text.
// The points are whole pixels, as a mouse at 1x zoom sends them. Chromium hit-tests
// a press at its fractional point but starts the drag from the floored point; when
// the two fall on different sides of a character's midpoint, the drag ends collapsed.
export async function selectLine(browser: Browser, element: Locator) {
  await element.scrollIntoView()
  const box = await element.boundingBox()
  if (!box) throw new Error("the element has no box on the page")
  const left = Math.ceil(box.x) + 2
  const right = Math.floor(box.x + box.width) - 2
  const y = Math.round(box.y + box.height / 2)
  await browser.mouse.move(left, y)
  await browser.mouse.down()
  await browser.mouse.move(Math.round((left + right) / 2), y)
  await browser.mouse.move(right, y)
  await browser.mouse.up()
}

// The open output's app-drawn chart labels: categories, then each bar's value as written.
export const chartLabels = (browser: Browser) =>
  browser.evaluate(() => {
    const root = document.querySelector('[data-testid="output-page"]')?.shadowRoot
    return Array.from(root?.querySelectorAll("[data-chart-render] text.aiw-chart-label") ?? [], (node) => node.textContent ?? "")
  })

// The email header of each page in a region (the open file's view; a History
// revision's Before and After), as the page shows it: the mail look's drawn
// nodes (with their generated words) and the stored fields, in order, each with
// its display and outline style, and the mask image its ::before draws (the
// person icon of a sender named "[You]", L742).
export const emailHeaders = (browser: Browser, scope: string) =>
  browser.evaluate((scope: string) =>
    Array.from(document.querySelectorAll(`${scope} [data-testid="output-page"]`), (host) =>
      Array.from(host.shadowRoot?.querySelector("header[data-email]")?.children ?? [], (node) => ({
        drawn: node.getAttribute("data-aiw-render"),
        generated: getComputedStyle(node, "::before").content,
        generatedFrom: node.getAttribute("data-aiw-text"),
        field: node.getAttribute("data-field"),
        text: node.textContent ?? "",
        display: getComputedStyle(node).display,
        outline: getComputedStyle(node).outlineStyle,
        icon: getComputedStyle(node, "::before").maskImage,
      }))), scope)

export type EmailHeaderNode = Awaited<ReturnType<typeof emailHeaders>>[number][number]

// The H10 token values the app defines for a theme, as computed rgb() strings.
export function themeTokens(theme: "light" | "dark"): Record<string, string> {
  const tokens: Record<string, string> = {}
  for (const declaration of docTokenDeclarations(theme).split(";")) {
    const [name, value] = declaration.split(":")
    if (!name.startsWith("--")) continue
    const hex = value.replace("#", "")
    tokens[name] = `rgb(${[0, 2, 4].map((at) => parseInt(hex.slice(at, at + 2), 16)).join(", ")})`
  }
  return tokens
}

// The theme tokens as the token value strings a source script reads.
export function themeHex(theme: "light" | "dark"): Record<string, string> {
  return Object.fromEntries(docTokenDeclarations(theme).split(";").map((declaration) => declaration.split(":")))
}

// The candidate API as a second client of the same session: its own HTTP
// requests with the session cookies and CSRF token, outside the page.
async function candidateApi<T>(app: App, browser: Browser, sessionId: string, path: string, body?: unknown) {
  const cookies = await browser.cookies()
  const headers: Record<string, string> = { cookie: cookies.map((cookie) => `${cookie.name}=${cookie.value}`).join("; "), accept: "application/json" }
  if (body !== undefined) {
    const csrf = cookies.find((cookie) => cookie.name === `aiw-csrf.${sessionId}`)?.value ?? ""
    Object.assign(headers, { "content-type": "application/json", "x-csrf-token": decodeURIComponent(csrf), "idempotency-key": randomUUID() })
  }
  const response = await fetch(new URL(`/api/candidate/${sessionId}/${path}`, app.baseUrl), {
    method: body === undefined ? "GET" : "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  return { status: response.status, body: (await response.json()) as T }
}

type Revision = { revision_id: string; revision_number: number; content: string; metadata?: Record<string, unknown> }
type Artifact = { artifact_id: string; title: string; latest_revision: Revision }

export async function latestRevision(app: App, browser: Browser, sessionId: string, artifactId: string): Promise<Revision> {
  const read = await candidateApi<Artifact>(app, browser, sessionId, `workspace/artifacts/${artifactId}`)
  expect(read.status).toBe(200)
  return read.body.latest_revision
}

// Saves one set_text op on the latest revision, as another tab of the session would.
export async function saveText(app: App, browser: Browser, sessionId: string, artifactId: string, id: string, expectedText: string, html: string) {
  const base = await latestRevision(app, browser, sessionId, artifactId)
  const saved = await candidateApi<{ artifact: Artifact }>(app, browser, sessionId, `workspace/artifacts/${artifactId}/revisions`, {
    schema_version: "output_transaction_v1",
    base_revision_id: base.revision_id,
    client_save_id: randomUUID(),
    ops: [{ kind: "set_text", id, expected_text: expectedText, html }],
  })
  expect(saved.status).toBe(201)
  return saved.body.artifact.latest_revision
}

function replaceBody(value: unknown, artifactId: string, html: string): void {
  if (Array.isArray(value)) {
    for (const item of value) replaceBody(item, artifactId, html)
    return
  }
  if (value === null || typeof value !== "object") return
  const record = value as Record<string, unknown>
  if (record.artifact_id === artifactId && typeof record.content === "string") record.content = html
  for (const item of Object.values(record)) replaceBody(item, artifactId, html)
}

// The id of the artifact with this title, from the session's workspace list.
export async function artifactIdOf(app: App, browser: Browser, sessionId: string, title: string) {
  const list = await candidateApi<{ items: Artifact[] }>(app, browser, sessionId, "workspace/artifacts")
  const artifact = list.body.items.find((item) => item.title === title)
  if (!artifact) throw new Error(`The workspace has no file named ${title}.`)
  return artifact.artifact_id
}

// Every workspace read the page makes from now on carries `html` as the
// stored body of one source: a source that pack review would refuse, served
// as if it had passed. The API and its stored content stay unchanged.
export async function serveSourceBody(browser: Browser, artifactId: string, html: string) {
  await browser.route(/\/api\/candidate\/[^/]+\/workspace\/artifacts(\/[^/?]+)?(\?.*)?$/, async (route) => {
    if (route.request.method !== "GET") {
      await route.fallback()
      return
    }
    const cookie = (await browser.cookies()).map((item) => `${item.name}=${item.value}`).join("; ")
    const response = await fetch(route.request.url, { headers: { cookie, accept: "application/json" } })
    const body: unknown = await response.json()
    replaceBody(body, artifactId, html)
    await route.fulfill({ status: response.status, json: body as never })
  })
}

// A complete source body that the frame's prefix check accepts.
export function sourceBody(title: string, body: string, script: string) {
  return [
    "<!DOCTYPE html>",
    '<html lang="en">',
    "<head>",
    '<meta charset="utf-8">',
    `<title>${title}</title>`,
    "</head>",
    `<body>${body}`,
    '<script type="application/json" data-source-data="e2e">{"fixture": true}</script>',
    `<script>${script}</script>`,
    "</body>",
    "</html>",
  ].join("\n")
}
