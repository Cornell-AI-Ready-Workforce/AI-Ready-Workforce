import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { createOrganization, employeeLink, libraryScenarioId, operatorToken, orgOrigin } from "./support/operator-api"

// The ways in from a link: the employee personal link (/l/<token>) on an org
// host, the study front door (/) and the fixed copy of the link-unavailable and
// try-out unavailable pages. The operator API arranges each organization,
// its scenario (E2E library fixture A, imported by the qa-stack bootstrap) and
// the employee upload that issues the link. Smoke provider; no model calls.
const slug = (name: string) => `${name}-${Date.now().toString(36)}`

test("a personal link shows the organization, and Start opens the task introduction and then the workspace", { timeout: 180_000 }, async ({ app, screen, browser }) => {
  const token = await operatorToken()
  const run = slug("link-e2e")
  const org = await createOrganization(token, run)
  const link = await employeeLink(token, org.id, await libraryScenarioId(token, "E2E library fixture A"), `ada@${org.domain}`)
  expect(new URL(link).origin).toBe(orgOrigin(run))

  await app.open(link)
  await expect(screen.getByRole("heading", org.name, { level: 1 })).toBeVisible()
  await screen.getByRole("button", "Start").click()

  await expect.poll(async () => new URL(await browser.url()).pathname, { timeout: 60_000 }).toMatch(/^\/session\/[^/]+\/launch$/)
  await screen.getByRole("button", "Begin the task").click()
  await expect(screen.getByRole("region", "Candidate workspace")).toBeVisible({ timeout: 60_000 })
})

test("an unknown personal link on an org host shows that the link is not valid", async ({ app, screen }) => {
  const run = slug("badlink-e2e")
  const org = await createOrganization(await operatorToken(), run)

  await app.open(`${orgOrigin(run)}/l/not-a-real-link-token`)

  const alert = screen.getByRole("alert").filter({ hasText: "This link is not valid" })
  await expect(alert).toBeVisible()
  await expect(alert).toContainText(`Ask your ${org.name} contact for a new link.`)
  await expect(screen.getByRole("button", "Start")).toHaveCount(0)
})

test("the link-unavailable page shows the fixed copy for each reason", async ({ app, screen }) => {
  const pages = [
    ["?reason=not_found", "This session couldn’t be found", "We couldn’t open a session from this link. Contact your facilitator for a new invitation."],
    ["?reason=not_ready", "This assessment can’t start yet", "Contact your facilitator."],
    ["", "This link has expired or been used", "Contact your facilitator for a new invitation."],
  ] as const
  for (const [query, heading, body] of pages) {
    await app.open(`/link-unavailable${query}`)
    await expect(screen.getByRole("heading", { level: 1 })).toHaveText(heading)
    await expect(screen.getByText(body, { exact: true })).toBeVisible()
  }
})

test("the study front door without all three Connect ids shows Invalid assessment link", async ({ app, screen }) => {
  await app.open("/?participantId=e2e-participant&assignmentId=e2e-assignment")

  await expect(screen.getByRole("heading", { level: 1 })).toHaveText("Invalid assessment link")
})

test("the try-out unavailable page shows the heading for each reason, and an unknown reason reads as a failed connection", async ({ app, screen }) => {
  const pages = [
    ["missing_fields", "Invalid assessment link"],
    ["closed", "This assessment has ended"],
    ["rate_limited", "Too many attempts"],
    ["unavailable", "Connection failed"],
    ["not-a-reason", "Connection failed"],
  ] as const
  for (const [reason, heading] of pages) {
    await app.open(`/tryout/unavailable?reason=${reason}`)
    await expect(screen.getByRole("heading", { level: 1 })).toHaveText(heading)
  }
})
