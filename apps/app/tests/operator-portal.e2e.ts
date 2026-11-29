import { describe, test } from "@e2e-dev/web"
import { expect } from "e2e"

// The operator portal lives on the platform host. Its JWT sits in
// sessionStorage, which saved e2e sessions do not keep, so one serial group
// signs in once and moves through the portal with its own navigation.
const PLATFORM_ORIGIN = "http://localhost:3024"
const RUN = `ops-e2e-${Date.now()}`
const ORG_NAME = `Ops Audit ${RUN}`

function operatorCredential(name: "AIW_E2E_OPERATOR_EMAIL" | "AIW_E2E_OPERATOR_PASSWORD"): string {
  const value = process.env[name]
  if (!value) throw new Error(`${name} must name an allowlisted operator credential for the API under test`)
  return value
}

describe("operator portal", { serial: true }, () => {
  test("an allowlisted operator signs in", async ({ app, screen }) => {
    await app.open(PLATFORM_ORIGIN + "/operator")
    await expect(screen.getByRole("heading", "Sign in")).toBeVisible()
    await screen.getByLabel("Email").fill(operatorCredential("AIW_E2E_OPERATOR_EMAIL"))
    await screen.getByLabel("Password").fill(operatorCredential("AIW_E2E_OPERATOR_PASSWORD"))
    await screen.getByRole("button", "Sign in").tap()

    await expect(screen.getByRole("heading", "Organizations")).toBeVisible()
    await expect(screen.getByRole("columnheader", "Email domain")).toBeVisible()
  })

  test("the operator creates an organization and opens its detail", async ({ screen, browser }) => {
    await screen.getByRole("button", "Create organization").tap()
    const dialog = screen.getByRole("dialog", "Create organization")
    await dialog.getByLabel("Name").fill(ORG_NAME)
    await dialog.getByLabel("Slug").fill(RUN)
    await dialog.getByLabel("Allowed email domain").fill(`${RUN}.example.com`)
    await dialog.getByRole("button", "Create organization").tap()

    await expect(browser).toHaveURL(/\/operator\/organizations\/[^/]+$/)
    await expect(screen.getByRole("heading", ORG_NAME)).toBeVisible()
    await expect(screen.getByText(`@${RUN}.example.com`)).toBeVisible()
    await expect(screen.getByRole("heading", "Assigned scenarios")).toBeVisible()
    await expect(screen.getByRole("heading", "Staff")).toBeVisible()
  })

  test("the operator renames and suspends the organization, then reactivates it", async ({ screen, browser }) => {
    const detailUrl = await browser.url()
    await expect(screen.getByText("Active")).toBeVisible()
    await screen.getByRole("button", "Edit organization").tap()
    const dialog = screen.getByRole("dialog", "Edit organization")
    await expect(dialog.getByRole("heading", "Entry")).toBeVisible()
    await expect(dialog.getByRole("combobox", "Study entry run")).toHaveText("None")
    await expect(dialog.getByRole("button", "Save")).toBeDisabled()
    await dialog.getByLabel("Name").fill(`${ORG_NAME} renamed`)
    await dialog.getByRole("button", "Suspended").tap()
    await dialog.getByRole("button", "Save").tap()

    await expect(dialog).toBeHidden()
    await expect(screen.getByRole("heading", `${ORG_NAME} renamed`)).toBeVisible()
    await expect(screen.getByText("Suspended")).toBeVisible()
    // The host keeps the original slug. The Organizations list stays mounted but
    // hidden after the earlier navigation (Activity) and lists the same host.
    await expect(screen.getByText(`${RUN}.${new URL(PLATFORM_ORIGIN).host}`, { visible: true })).toBeVisible()
    expect(await browser.url()).toBe(detailUrl)

    await screen.getByRole("button", "Edit organization").tap()
    await screen.getByRole("dialog", "Edit organization").getByRole("button", "Active").tap()
    await screen.getByRole("dialog", "Edit organization").getByRole("button", "Save").tap()
    await expect(screen.getByText("Active")).toBeVisible()
  })

  test("the scenario library renders", async ({ screen }) => {
    await screen.getByRole("navigation", "Operator navigation").getByRole("link", "Scenarios").tap()

    await expect(screen.getByRole("heading", "Scenarios")).toBeVisible()
    await expect(screen.getByRole("columnheader", "Dimensions")).toBeVisible()
  })

  test("usage renders its tiles and tables", async ({ screen }) => {
    await screen.getByRole("navigation", "Operator navigation").getByRole("link", "Usage").tap()

    await expect(screen.getByRole("heading", "Usage")).toBeVisible()
    for (const tile of ["Calls", "Input tokens", "Output tokens", "Unpriced calls", "Missing attribution", "Spend per call"]) {
      await expect(screen.getByText(tile).first()).toBeVisible()
    }
    for (const section of ["By category", "By model", "By organization"]) {
      await expect(screen.getByRole("heading", section)).toBeVisible()
    }
  })

  test("the raw candidate data download returns a ZIP", async ({ screen, browser }) => {
    await screen.getByRole("navigation", "Operator navigation").getByRole("link", "Organizations").tap()
    await expect(screen.getByRole("heading", "Organizations")).toBeVisible()

    const [response] = await Promise.all([
      browser.waitForResponse("**/api/operator/candidate-data"),
      screen.getByRole("button", "Download raw candidate data").tap(),
    ])
    expect(response.status).toBe(200)
    expect(response.headers["content-type"]).toBe("application/zip")
  })
})
