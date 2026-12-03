import { describe, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { addStaff, createOrganization, operatorCredential, operatorToken, PLATFORM_ORIGIN } from "./support/operator-api"

// The operator's read-only view of an organization's portal: Enter org on the
// detail page opens view/dashboard under the operator banner, Team opens
// view/team with no write controls, and Exit returns to the detail page. The
// operator API creates the organization and one staff account. The operator
// JWT sits in sessionStorage, so one serial group signs in once and keeps its tab.
const RUN = `view-e2e-${Date.now().toString(36)}`

let detailUrl = ""
let orgName = ""
let email = ""

describe("operator portal view", { serial: true }, () => {
  test("Enter org opens the dashboard under the read-only operator banner", async ({ app, screen, browser }) => {
    const token = await operatorToken()
    const org = await createOrganization(token, RUN)
    orgName = org.name
    email = `admin@${org.domain}`
    await addStaff(token, org.id, email)
    detailUrl = `${PLATFORM_ORIGIN}/operator/organizations/${org.id}`

    await browser.setViewport({ width: 1440, height: 900 })
    await app.open(`${PLATFORM_ORIGIN}/operator`)
    await screen.getByLabel("Email").fill(operatorCredential("AIW_E2E_OPERATOR_EMAIL"))
    await screen.getByLabel("Password").fill(operatorCredential("AIW_E2E_OPERATOR_PASSWORD"))
    await screen.getByRole("button", "Sign in").click()
    await expect(screen.getByRole("heading", "Organizations")).toBeVisible({ timeout: 15_000 })
    await app.open(detailUrl)
    await expect(screen.getByRole("heading", orgName)).toBeVisible()

    await screen.getByRole("button", "Enter org").click()

    await expect(browser).toHaveURL(`${detailUrl}/view/dashboard`)
    const banner = screen.getByRole("status").filter({ hasText: "Operator view" })
    await expect(banner).toContainText(`${orgName} · Read only`)
    await expect(banner.getByRole("button", "Exit")).toBeVisible()
    await expect(screen.getByRole("heading", "Dashboard")).toBeVisible({ timeout: 30_000 })
    await expect(screen.getByRole("navigation", "Primary navigation").getByRole("link", "Dashboard")).toHaveAttribute("aria-current", "page")
    // The operator pages stay mounted but hidden after a navigation (Activity), so only the shown copy counts.
    await expect(screen.getByText(operatorCredential("AIW_E2E_OPERATOR_EMAIL"), { visible: true })).toBeVisible()
  })

  test("the date range reloads the viewed dashboard for 7 days", async ({ screen }) => {
    const range = screen.getByRole("group", "Date range")
    await expect(range.getByRole("button", "30 days")).toHaveAttribute("aria-pressed", "true")

    await range.getByRole("button", "7 days").click()

    await expect(range.getByRole("button", "7 days")).toHaveAttribute("aria-pressed", "true")
    await expect(range.getByRole("button", "30 days")).toHaveAttribute("aria-pressed", "false")
    await expect(screen.getByRole("heading", "Dashboard")).toBeVisible()
  })

  test("Team lists the staff account with no write controls", async ({ screen, browser }) => {
    await screen.getByRole("navigation", "Primary navigation").getByRole("link", "Team").click()

    await expect(browser).toHaveURL(`${detailUrl}/view/team`)
    await expect(screen.getByRole("heading", "Team")).toBeVisible({ timeout: 30_000 })
    await expect(screen.getByRole("navigation", "Primary navigation").getByRole("link", "Team")).toHaveAttribute("aria-current", "page")
    const row = screen.getByRole("row").filter({ hasText: email })
    await expect(row).toContainText("Org admin")
    await expect(row.getByRole("button", "Disable")).toHaveCount(0)
    await expect(screen.getByRole("button", "Add teammate")).toBeDisabled()
    await expect(screen.getByRole("status").filter({ hasText: "Operator view" })).toContainText(`${orgName} · Read only`)
  })

  test("Exit returns to the organization's detail page", async ({ screen, browser }) => {
    await screen.getByRole("status").filter({ hasText: "Operator view" }).getByRole("button", "Exit").click()

    await expect(browser).toHaveURL(detailUrl)
    await expect(screen.getByRole("heading", orgName)).toBeVisible()
    await expect(screen.getByRole("button", "Enter org")).toBeVisible()
  })
})
