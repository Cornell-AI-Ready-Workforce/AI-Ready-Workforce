import { execFile } from "node:child_process"
import { fileURLToPath } from "node:url"
import path from "node:path"
import type { Browser } from "@e2e-dev/web"
import { expect, type App, type Screen } from "e2e"
import { adminToken, operatorToken } from "./operator-api"

// Seeds one candidate session through apps/api/scripts/seed_qa_session.py. It
// imports the seed with this worker's shared operator token (operator-api.ts),
// passed as AIW_QA_OPERATOR_TOKEN, and creates the session with the worker's
// shared admin token, passed as AIW_API_TOKEN, so a seed adds no token request.
// Open the session within 180 s.
const REPO_ROOT = fileURLToPath(new URL("../../../../", import.meta.url))
const SEED_SCRIPT = path.join(REPO_ROOT, "apps/api/scripts/seed_qa_session.py")

export type SeedState = "fresh" | "post-tour" | "submitted"
export type FeedbackCondition = "ai_feedback" | "ai_feedback_chat" | "self_reflection"

// The launch path carries the launch token: open it only with openSeededSession.
export type SeededSession = { sessionId: string; launchPath: string }

// appBaseUrl is the runner target (the `app.baseUrl` fixture), so the seeded
// link has the same origin as the app the runner drives.
export async function seedCandidateSession(
  appBaseUrl: string | undefined,
  state: SeedState,
  feedbackCondition: FeedbackCondition = "ai_feedback",
  // Without a manifest the seeder uses the Recovery Day v3 pack (HTML formats, L697).
  manifest?: string,
): Promise<SeededSession> {
  if (!appBaseUrl) throw new Error("The runner target declares no app URL. Set APP_URL.")
  const args = [SEED_SCRIPT, "--state", state, "--feedback-condition", feedbackCondition, "--app-base-url", appBaseUrl, "--json"]
  if (manifest) args.push("--manifest", path.join(REPO_ROOT, manifest))
  const env = { ...process.env, AIW_QA_OPERATOR_TOKEN: await operatorToken(), AIW_API_TOKEN: await adminToken() }
  return new Promise((resolve, reject) => {
    execFile("uv", ["run", "--no-sync", "python", ...args], { cwd: REPO_ROOT, env, timeout: 170_000 }, (error, stdout, stderr) => {
      if (error) {
        const reason = stderr.trim().split("\n").at(-1) ?? error.message
        reject(new Error(`seed failed: ${reason}`))
        return
      }
      const seeded = JSON.parse(stdout) as { session_id: string; url: string }
      const link = new URL(seeded.url)
      const target = new URL(appBaseUrl)
      if (link.origin !== target.origin) {
        reject(new Error(`The seeded link's origin ${link.origin} is not the runner target ${target.origin}.`))
        return
      }
      resolve({ sessionId: seeded.session_id, launchPath: link.pathname + link.search })
    })
  })
}

const SAME_SITE = { strict: "Strict", lax: "Lax", none: "None" } as const

// The browser never requests the launch link. The runner records the page's
// navigations and every 4xx or 5xx response with its full URL in
// .e2e/report.json and the trace page, and it redacts only values configured
// in `secrets`, which a test cannot add at run time. So this worker process
// asks the launch route for the session cookies, gives them to the browser,
// and opens the session's own start path. An error names only the status.
export async function openSeededSession(app: Pick<App, "baseUrl" | "open">, browser: Browser, session: SeededSession) {
  const base = app.baseUrl
  if (!base) throw new Error("The runner target declares no app URL. Set APP_URL.")
  const launch = await fetch(new URL(session.launchPath, base), { redirect: "manual" })
  const start = new URL(launch.headers.get("location") ?? "/", base)
  if (launch.status !== 307 || !start.pathname.startsWith("/session/")) {
    throw new Error(`The launch route answered ${launch.status} without a redirect to the session.`)
  }
  await browser.setCookies(launch.headers.getSetCookie().map((header) => {
    const [pair, ...attributes] = header.split(";").map((part) => part.trim())
    const flags = attributes.map((attribute) => attribute.toLowerCase())
    const sameSite = flags.find((flag) => flag.startsWith("samesite="))?.slice("samesite=".length) ?? "lax"
    return {
      name: pair.slice(0, pair.indexOf("=")),
      value: pair.slice(pair.indexOf("=") + 1),
      url: base,
      httpOnly: flags.includes("httponly"),
      secure: flags.includes("secure"),
      sameSite: SAME_SITE[sameSite as keyof typeof SAME_SITE],
    }
  }))
  await app.open(start.pathname + start.search)
}

// A submitted session's link opens the launch page; Continue goes to the
// feedback page, which sends the control arm on to the reflection page.
export async function openSubmittedSession(
  app: Pick<App, "baseUrl" | "open">,
  screen: Screen,
  browser: Browser,
  seeded: SeededSession,
  page: "feedback" | "reflection",
) {
  await openSeededSession(app, browser, seeded)
  const path = async () => new URL(await browser.url()).pathname
  await expect.poll(async () => /\/session\/[^/]+\/(launch|feedback|reflection)/.test(await path()), { timeout: 60_000 }).toBe(true)
  if (/\/launch/.test(await path())) await screen.getByRole("button", "Continue your assessment").click()
  await expect.poll(async () => new RegExp(`/session/[^/]+/${page}`).test(await path()), { timeout: 60_000 }).toBe(true)
}

// Both arms rate their work in the score wait card before the report or the
// reflection opens. The button reads "Save self-assessment" while grading runs
// and "See my feedback" after it ends; the poll in the page can switch it.
export async function rateSelfAssessment(screen: Screen, timeout = 180_000) {
  const choice = screen.getByRole("radio", "4")
  await expect(choice).toBeVisible({ timeout })
  // The server renders the card, so a click can land before React hydrates and
  // do nothing. Choosing again is harmless, so the click repeats until it holds.
  await expect.poll(async () => {
    await choice.click()
    return choice.isChecked()
  }, { timeout: 30_000, intervals: [1000] }).toBe(true)
  await screen.getByRole("button", /^(Save self-assessment|See my feedback)$/).click()
}

// app.screenshot keeps CSS animations running, so a shot taken as a dialog
// opens catches it mid fade-in. Resolves when every finite animation on the
// page has ended.
export const animationsEnded = (browser: Browser) =>
  browser.evaluate(async () => {
    const finite = document.getAnimations().filter((animation) => animation.effect?.getComputedTiming().endTime !== Infinity)
    await Promise.all(finite.map((animation) => animation.finished.catch(() => undefined)))
    return finite.length
  })
