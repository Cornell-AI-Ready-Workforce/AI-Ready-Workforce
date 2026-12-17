import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { createOrganization, employeeLink, libraryScenarioId, operatorToken, orgOrigin } from "./support/operator-api"

// The ways in from a link: the employee personal link (/l/<token>) on an org
// host, the study front door (/), and the link-unavailable and try-out
// unavailable pages. The operator API arranges each organization,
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
  await expect(screen.getByText("You play a role on a made-up team. The people and data are invented.")).toBeVisible()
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

// One open per page proves the route renders; the copy for each reason is
// covered by the page tests in __tests__/app.
test("the link-unavailable page renders", async ({ app, screen }) => {
  await app.open("/link-unavailable?reason=not_ready")

  await expect(screen.getByRole("heading", { level: 1 })).toHaveText("This assessment can’t start yet")
})

test("the study front door without all three Connect ids shows Invalid assessment link", async ({ app, screen }) => {
  await app.open("/?participantId=e2e-participant&assignmentId=e2e-assignment")

  await expect(screen.getByRole("heading", { level: 1 })).toHaveText("Invalid assessment link")
})

test("the try-out unavailable page renders", async ({ app, screen }) => {
  await app.open("/tryout/unavailable?reason=closed")

  await expect(screen.getByRole("heading", { level: 1 })).toHaveText("This assessment has ended")
})
