import { test } from "@e2e-dev/web"
import { expect } from "e2e"

// Operator flow for the internal scenario library: browse, open, assign to a
// fresh organization, see the run, remove. Needs an operator allowlist on the
// API (AIW_PLATFORM_OPERATOR_EMAILS / _PASSWORD) and these credentials in the
// runner env.
// The qa-stack bootstrap imports three published, registered fixtures before the
// app answers (qa_library_fixture.py). The assign test uses E2E library fixture A,
// the registration edit test B and the retire test C.
const API_URL = process.env.AIW_API_BASE_URL ?? "http://localhost:8881"
const EMAIL = process.env.AIW_E2E_OPERATOR_EMAIL ?? ""
const PASSWORD = process.env.AIW_E2E_OPERATOR_PASSWORD ?? ""

interface LibraryScenario {
  id: string
  slug: string | null
  name: string
  status: string
  registered: boolean
  availability: "all" | "restricted" | null
  organization_id: string | null
}

async function libraryScenarios(token: string): Promise<LibraryScenario[] | { skip: string }> {
  const response = await fetch(`${API_URL}/v1/operator/scenarios`, { headers: { Authorization: `Bearer ${token}` } })
  if (response.status === 409) return { skip: "no scenario library: run make create-scenario-library" }
  expect(response.status).toBe(200)
  return (await response.json()).items
}

async function operatorToken(): Promise<{ token: string } | { skip: string }> {
  if (!EMAIL || !PASSWORD) return { skip: "AIW_E2E_OPERATOR_EMAIL and AIW_E2E_OPERATOR_PASSWORD are not set" }
  const response = await fetch(`${API_URL}/v1/auth/operator-token`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ email: EMAIL, password: PASSWORD }),
  })
  // The API returns 404 when no operator allowlist or password is configured.
  if (response.status === 404) return { skip: "operator sign-in is disabled on this API (no operator allowlist)" }
  expect(response.status).toBe(201)
  return { token: (await response.json()).access_token }
}

async function libraryFixture(token: string, letter: "A" | "B" | "C"): Promise<LibraryScenario | { skip: string }> {
  const items = await libraryScenarios(token)
  if ("skip" in items) return items
  const name = `E2E library fixture ${letter}`
  const scenario = items.find((item) => item.name === name)
  return scenario ?? { skip: `the library has no ${name}: the qa-stack bootstrap imports it (qa_library_fixture.py)` }
}

async function firstOrganizationName(token: string): Promise<string> {
  const response = await fetch(`${API_URL}/v1/operator/organizations?offset=0&limit=1`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  expect(response.status).toBe(200)
  const [organization] = (await response.json()).items
  if (!organization) throw new Error("the operator organization list is empty")
  return organization.name
}

test("an operator assigns a library scenario to a new organization and removes it", { timeout: 180_000 }, async ({ app, screen }) => {
  const auth = await operatorToken()
  test.skip("skip" in auth, "skip" in auth ? auth.skip : undefined)
  const scenario = await libraryFixture((auth as { token: string }).token, "A")
  test.skip("skip" in scenario, "skip" in scenario ? scenario.skip : undefined)
  const { slug: scenarioSlug, name: scenarioName } = scenario as LibraryScenario

  await app.open("/operator/scenarios")
  await screen.getByLabel("Email").fill(EMAIL)
  await screen.getByLabel("Password").fill(PASSWORD)
  await screen.getByRole("button", "Sign in").click()
  await expect(screen.getByRole("heading", "Scenarios")).toBeVisible({ timeout: 15_000 })

  await screen.getByRole("link", scenarioName).click()
  await expect(screen.getByRole("heading", scenarioName)).toBeVisible({ timeout: 15_000 })
  // The side panel shows the registered slug as its readable "Scenario ID".
  await expect(screen.getByLabel("Scenario ID")).toHaveValue(scenarioSlug ?? "")
  // Preview opens the employee session in a new tab; this page only shows the request settle without an error.
  await screen.getByRole("button", "Preview as employee").click()
  await expect(screen.getByRole("button", "Preview as employee")).toBeEnabled({ timeout: 15_000 })
  // Scoped to main: the Next.js route announcer is a page-level alert.
  await expect(screen.getByRole("main").getByRole("alert")).toBeHidden()

  const slug = `ops-e2e-${Date.now().toString(36)}`
  await screen.getByRole("link", "Organizations").click()
  await expect(screen.getByRole("heading", "Organizations")).toBeVisible({ timeout: 15_000 })
  await screen.getByRole("button", "Create organization").click()
  const createDialog = screen.getByRole("dialog")
  await createDialog.getByLabel("Name").fill(`Scenario audit ${slug}`)
  await createDialog.getByLabel("Slug").fill(slug)
  await createDialog.getByLabel("Allowed email domain").fill(`${slug}.example`)
  await createDialog.getByRole("button", "Create organization").click()
  await expect(screen.getByRole("heading", `Scenario audit ${slug}`)).toBeVisible({ timeout: 15_000 })
  await expect(screen.getByText("No assigned scenarios")).toBeVisible({ timeout: 15_000 })

  await screen.getByRole("button", "Add scenario").click()
  const addDialog = screen.getByRole("dialog")
  await addDialog.getByRole("radio", scenarioName, { exact: false }).click()
  // Fixed · AI feedback + chat, to see a chosen arm reach the assigned list. Fixture A has
  // one task, so Self-reflection is refused there (L569, L574).
  await expect(addDialog.getByRole("button", "Fixed")).toHaveAttribute("aria-pressed", "true")
  await addDialog.getByRole("combobox", "Arm").click()
  await screen.getByRole("option", "AI feedback + chat").click()
  await addDialog.getByRole("button", "Add scenario").click()
  await expect(screen.getByRole("dialog")).toBeHidden({ timeout: 15_000 })
  const assigned = screen.getByRole("row").filter({ hasText: scenarioName })
  await expect(assigned).toBeVisible({ timeout: 15_000 })
  await expect(assigned.getByText("Fixed · AI feedback + chat")).toBeVisible()

  await screen.getByRole("link", "Research data").click()
  await expect(screen.getByRole("rowheader").filter({ hasText: scenarioName })).toBeVisible({ timeout: 15_000 })
  await app.back()

  await screen.getByRole("row").filter({ hasText: scenarioName }).getByRole("button", "Remove").click()
  await expect(screen.getByText("No assigned scenarios")).toBeVisible({ timeout: 15_000 })
})

test("an operator edits a library scenario's registration from its side panel", { timeout: 120_000 }, async ({ app, browser, screen }) => {
  const auth = await operatorToken()
  test.skip("skip" in auth, "skip" in auth ? auth.skip : undefined)
  const { token } = auth as { token: string }
  const fixture = await libraryFixture(token, "B")
  test.skip("skip" in fixture, "skip" in fixture ? fixture.skip : undefined)
  const { name, availability } = fixture as LibraryScenario
  // Switch the availability, so a second run on the same stack also changes it.
  const organization = availability === "all" ? await firstOrganizationName(token) : null

  await app.open("/operator/scenarios")
  await screen.getByLabel("Email").fill(EMAIL)
  await screen.getByLabel("Password").fill(PASSWORD)
  await screen.getByRole("button", "Sign in").click()
  await screen.getByRole("link", name).click()
  const slug = `e2e-${Date.now().toString(36)}`
  await screen.getByLabel("Scenario ID").fill(slug)
  if (organization) {
    await screen.getByRole("radio", "One organization").click()
    await screen.getByRole("combobox", "Organization").click()
    await screen.getByRole("option", organization).click()
  } else {
    await screen.getByRole("radio", "All organizations").click()
  }
  const saved = browser.waitForResponse(/\/api\/operator\/scenarios\/[^/]+\/registration$/, { timeout: 15_000 })
  await screen.getByRole("button", "Save").click()
  expect((await saved).status).toBe(200)
  await expect(screen.getByRole("main").getByRole("alert")).toBeHidden()

  await screen.getByRole("link", "Scenarios").first().click()
  const edited = screen.getByRole("row").filter({ hasText: name })
  await expect(edited.getByText(slug)).toBeVisible({ timeout: 15_000 })
  await expect(edited.getByText(organization ?? "All organizations")).toBeVisible()
})

test("an operator retires a published scenario and it shows Retired", { timeout: 120_000 }, async ({ app, screen }) => {
  const auth = await operatorToken()
  test.skip("skip" in auth, "skip" in auth ? auth.skip : undefined)
  const fixture = await libraryFixture((auth as { token: string }).token, "C")
  test.skip("skip" in fixture, "skip" in fixture ? fixture.skip : undefined)
  const { name, status } = fixture as LibraryScenario
  // Retire is permanent; the qa-stack start rebuilds the library.
  test.skip(status !== "published", `${name} is ${status}: restart the qa-stack to rebuild the library`)

  await app.open("/operator/scenarios")
  await screen.getByLabel("Email").fill(EMAIL)
  await screen.getByLabel("Password").fill(PASSWORD)
  await screen.getByRole("button", "Sign in").click()
  await screen.getByRole("link", name).click()
  await screen.getByRole("button", "Retire").click()
  await screen.getByRole("dialog", "Retire scenario").getByRole("button", "Retire").click()
  // The dialog stays open until the retire request returns; wait for it before the page button check.
  await expect(screen.getByRole("dialog", "Retire scenario")).toBeHidden({ timeout: 15_000 })
  await expect(screen.getByRole("button", "Retire")).toBeHidden({ timeout: 15_000 })

  await screen.getByRole("link", "Scenarios").first().click()
  await expect(screen.getByRole("row").filter({ hasText: name }).getByText("Retired")).toBeVisible({ timeout: 15_000 })
})
