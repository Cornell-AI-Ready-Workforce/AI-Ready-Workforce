import { describe, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { addStaff, createOrganization, operatorToken, orgOrigin } from "./support/operator-api"

// The employer portal on an org host: account setup from the one-time link,
// Dashboard, Team, sign-out and sign-in. The operator API creates a fresh
// organization and its first staff account. The staff session is a cookie on
// the org host, so one serial group moves through the portal in one browser.
const RUN = `staff-e2e-${Date.now().toString(36)}`
const PASSWORD = "e2e-staff-password-1"

let origin = ""
let orgName = ""
let domain = ""
let email = ""
let setupUrl = ""

describe("staff portal", { serial: true }, () => {
  test("a signed-out visitor to the dashboard is sent to Sign in", async ({ app, screen, browser }) => {
    const token = await operatorToken()
    const org = await createOrganization(token, RUN)
    ;({ name: orgName, domain } = org)
    origin = orgOrigin(RUN)
    email = `admin@${domain}`
    setupUrl = await addStaff(token, org.id, email)
    expect(new URL(setupUrl).origin).toBe(origin)

    await app.open(`${origin}/dashboard`)

    await expect(screen.getByRole("heading", "Sign in")).toBeVisible()
    await expect(screen.getByText(orgName)).toBeVisible()
    await expect(browser).toHaveURL(`${origin}/sign-in`)
  })

  test("the setup link refuses a short password and a mismatch, then saves and opens the dashboard", async ({ app, screen, browser }) => {
    await app.open(setupUrl)
    await expect(screen.getByRole("heading", "Set your password")).toBeVisible()
    await expect(screen.getByLabel("Work email")).toHaveValue(email)
    const password = screen.getByLabel("New password")
    const confirm = screen.getByLabel("Confirm password")
    const save = screen.getByRole("button", "Save password")

    await password.fill("too-short")
    await confirm.fill("too-short")
    await save.click()
    await expect(screen.getByText("Use at least 15 characters.")).toBeVisible()

    await password.fill(PASSWORD)
    await confirm.fill(`${PASSWORD}x`)
    await save.click()
    await expect(screen.getByText("Passwords do not match.")).toBeVisible()

    await confirm.fill(PASSWORD)
    await save.click()

    await expect(screen.getByRole("heading", "Dashboard")).toBeVisible({ timeout: 30_000 })
    await expect(browser).toHaveURL(`${origin}/dashboard`)
    await expect(screen.getByRole("navigation", "Primary navigation").getByRole("link", "Dashboard")).toHaveAttribute("aria-current", "page")
  })

  test("the date range opens on 30 days and reloads the dashboard for 7 days", async ({ screen, browser }) => {
    const range = screen.getByRole("group", "Date range")
    await expect(range.getByRole("button", "30 days")).toHaveAttribute("aria-pressed", "true")

    await range.getByRole("button", "7 days").click()

    await expect(browser).toHaveURL(/\/dashboard\?range=7&group=all$/)
    await expect(range.getByRole("button", "7 days")).toHaveAttribute("aria-pressed", "true")
    await expect(range.getByRole("button", "30 days")).toHaveAttribute("aria-pressed", "false")
    await expect(screen.getByRole("heading", "Dashboard")).toBeVisible()
  })

  test("Team lists the signed-in admin as active, and Cancel closes the add form", async ({ screen, browser }) => {
    await screen.getByRole("navigation", "Primary navigation").getByRole("link", "Team").click()
    await expect(screen.getByRole("heading", "Team")).toBeVisible()
    const row = screen.getByRole("row").filter({ hasText: email })
    await expect(row).toContainText("Org admin")
    await expect(row).toContainText("Active")
    // The signed-in member gets no Disable on their own row.
    await expect(row.getByRole("button", "Disable")).toHaveCount(0)

    await screen.getByRole("button", "Add teammate").click()
    await expect(screen.getByLabel("Work email")).toBeVisible()
    await screen.getByRole("button", "Cancel").click()

    await expect(screen.getByLabel("Work email")).toHaveCount(0)
    await expect(screen.getByRole("button", "Add teammate")).toBeVisible()
    await expect(browser).toHaveURL(`${origin}/team`)
  })

  test("Sign out returns to Sign in, and the used setup link shows it has expired", async ({ app, screen, browser }) => {
    await screen.getByRole("button", "Sign out").click()
    await expect(screen.getByRole("heading", "Sign in")).toBeVisible({ timeout: 30_000 })
    await expect(browser).toHaveURL(`${origin}/sign-in`)

    await app.open(setupUrl)

    await expect(screen.getByRole("heading", "Setup link expired")).toBeVisible()
    await expect(screen.getByText(`Ask your ${orgName} org admin for a new setup link.`)).toBeVisible()
  })

  test("Forgot password? tells the member to ask their org admin", async ({ app, screen }) => {
    await app.open(`${origin}/sign-in`)

    await screen.getByRole("button", "Forgot password?").click()

    await expect(screen.getByText(`Ask your ${orgName} org admin for a new setup link.`)).toBeVisible()
    await expect(screen.getByRole("button", "Forgot password?")).toHaveCount(0)
  })

  test("sign-in refuses another domain and a wrong password, then signs in", async ({ app, screen, browser }) => {
    await app.open(`${origin}/sign-in`)
    const emailField = screen.getByLabel("Work email")
    const passwordField = screen.getByLabel("Password")
    const signIn = screen.getByRole("button", "Sign in")

    await emailField.fill("admin@other.example")
    await passwordField.fill(PASSWORD)
    await signIn.click()
    await expect(screen.getByText(`Use your @${domain} email.`)).toBeVisible()

    await emailField.fill(email)
    await passwordField.fill(`${PASSWORD}x`)
    await signIn.click()
    await expect(screen.getByText("Email or password is incorrect.")).toBeVisible()

    await passwordField.fill(PASSWORD)
    await signIn.click()

    await expect(screen.getByRole("heading", "Dashboard")).toBeVisible({ timeout: 30_000 })
    await expect(browser).toHaveURL(`${origin}/dashboard`)
  })

})
