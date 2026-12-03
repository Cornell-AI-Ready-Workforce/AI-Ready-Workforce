import { describe, test } from "@e2e-dev/web"
import { expect, type Screen } from "e2e"
import { createOrganization, operatorCredential, operatorToken, PLATFORM_ORIGIN } from "./support/operator-api"

// Every way out of an operator portal dialog (Esc, Cancel, the X and a click
// on the backdrop) closes it and drops what was typed. The operator JWT sits
// in sessionStorage, so one serial group signs in once and keeps its tab.
const RUN = `dialog-e2e-${Date.now().toString(36)}`

type ClosePath = "Esc" | "Cancel" | "X" | "backdrop"

async function close(screen: Screen, path: ClosePath) {
  const dialog = screen.getByRole("dialog")
  // Esc goes to the Name field, where the typing left the focus.
  if (path === "Esc") await dialog.getByLabel("Name").press("Escape")
  if (path === "Cancel") await dialog.getByRole("button", "Cancel").click()
  if (path === "X") await dialog.getByRole("button", "Close").click()
  // The dialog is 580 px wide and centred, so the left edge of a 1440 px viewport is backdrop.
  if (path === "backdrop") await screen.tapAt({ x: 8, y: "50%" })
}

describe("operator dialogs", { serial: true }, () => {
  test("the operator signs in to the portal", async ({ app, screen, browser }) => {
    await browser.setViewport({ width: 1440, height: 900 })
    await app.open(PLATFORM_ORIGIN + "/operator")
    await screen.getByLabel("Email").fill(operatorCredential("AIW_E2E_OPERATOR_EMAIL"))
    await screen.getByLabel("Password").fill(operatorCredential("AIW_E2E_OPERATOR_PASSWORD"))
    await screen.getByRole("button", "Sign in").click()

    await expect(screen.getByRole("heading", "Organizations")).toBeVisible({ timeout: 15_000 })
  })

  for (const path of ["Esc", "Cancel", "X", "backdrop"] as const) {
    test(`${path} closes Create organization and drops the draft`, async ({ screen }) => {
      const draft = `${RUN} ${path} draft`
      await screen.getByRole("button", "Create organization").click()
      await screen.getByRole("dialog", "Create organization").getByLabel("Name").fill(draft)

      await close(screen, path)

      await expect(screen.getByRole("dialog")).toBeHidden()
      await expect(screen.getByText(draft)).toHaveCount(0)
      await screen.getByRole("button", "Create organization").click()
      await expect(screen.getByRole("dialog", "Create organization").getByLabel("Name")).toHaveValue("")
      await expect(screen.getByRole("dialog", "Create organization").getByLabel("Slug")).toHaveValue("")
      await close(screen, "Cancel")
      await expect(screen.getByRole("dialog")).toBeHidden()
    })
  }

  test("Esc closes Edit organization without saving the rename", async ({ app, screen }) => {
    const org = await createOrganization(await operatorToken(), RUN)
    await app.open(`${PLATFORM_ORIGIN}/operator/organizations/${org.id}`)
    await expect(screen.getByRole("heading", org.name)).toBeVisible({ timeout: 15_000 })
    await screen.getByRole("button", "Edit organization").click()
    const dialog = screen.getByRole("dialog", "Edit organization")
    await dialog.getByLabel("Name").fill(`${org.name} renamed`)

    await close(screen, "Esc")

    await expect(dialog).toBeHidden()
    await expect(screen.getByRole("heading", org.name)).toBeVisible()
    await screen.getByRole("button", "Edit organization").click()
    await expect(dialog.getByLabel("Name")).toHaveValue(org.name)
    await expect(dialog.getByRole("button", "Save")).toBeDisabled()
  })
})
