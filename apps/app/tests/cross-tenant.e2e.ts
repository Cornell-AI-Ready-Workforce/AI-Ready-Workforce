import { describe, test } from "@e2e-dev/web"
import { expect } from "e2e"
import { ERROR_PAGE_COPY } from "@/lib/error-page-copy"
import { assessmentSessionCookieNames } from "../lib/aiw/assessment-session-cookies"

// Two fresh orgs per run on the shared QA stack. The dev bootstrap API creates
// them; nothing here deletes orgs, because other runs share the stack.
const API = process.env.AIW_API_BASE_URL ?? "http://127.0.0.1:8881"
const PLATFORM_ORIGIN = "http://localhost:3024"
const RUN = `tenant-audit-${Date.now()}`
const ORG_A = `${RUN}-a`
const ORG_B = `${RUN}-b`
const orgOrigin = (slug: string) => `http://${slug}.localhost:3024`

function bootstrapToken(): string {
  const value = process.env.AIW_BOOTSTRAP_TOKEN
  if (!value) throw new Error("AIW_BOOTSTRAP_TOKEN must match the API under test")
  return value
}

async function api(path: string, init: { method?: string; headers?: Record<string, string>; body?: unknown }) {
  const response = await fetch(API + path, {
    method: init.method ?? "GET",
    headers: { "content-type": "application/json", ...init.headers },
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
  })
  const text = await response.text()
  if (!response.ok) throw new Error(`${init.method ?? "GET"} ${path} -> ${response.status}: ${text.slice(0, 300)}`)
  return JSON.parse(text)
}

async function bootstrapOrg(slug: string): Promise<{ organizationId: string }> {
  const headers = { "X-Bootstrap-Token": bootstrapToken() }
  const bootstrapped = await api("/v1/dev/bootstrap-org", {
    method: "POST",
    headers,
    body: {
      name: `Tenant Audit ${slug}`,
      slug,
      admin_email: `admin@${slug}.test`,
      hiring_manager_email: `hm@${slug}.test`,
      hiring_specialist_email: `hs@${slug}.test`,
    },
  })
  return { organizationId: bootstrapped.organization.organization_id as string }
}

// The org portal staff endpoint accepts only org_admin and org_staff, and the dev bootstrap
// creates legacy roles; the bootstrap token endpoint provisions an org_staff membership.
async function orgStaffSession(organizationId: string, slug: string): Promise<{ token: string; membershipId: string }> {
  const issued = await api("/v1/auth/token", {
    method: "POST",
    headers: { "X-Bootstrap-Token": bootstrapToken() },
    body: { role: "org_staff", user_id: `${slug}_org_staff`, tenant_id: organizationId },
  })
  const claims = JSON.parse(Buffer.from(issued.access_token.split(".")[1], "base64url").toString())
  return { token: issued.access_token as string, membershipId: claims.membership_id as string }
}

let orgIdA = ""
let orgIdB = ""

describe("cross-tenant isolation", { serial: true }, () => {
  test("org A's session replayed on org B's host is refused", async ({ app, screen, browser }) => {
    orgIdA = (await bootstrapOrg(ORG_A)).organizationId
    orgIdB = (await bootstrapOrg(ORG_B)).organizationId
    const staff = await orgStaffSession(orgIdA, ORG_A)
    await browser.setCookies([{ name: "aiw-staff-session", value: staff.token, url: orgOrigin(ORG_B) }])
    await app.open(`${orgOrigin(ORG_B)}/dashboard`)
    await expect(screen.getByRole("heading", ERROR_PAGE_COPY["wrong-organization"].heading)).toBeVisible()
    await expect(screen.getByRole("heading", "Dashboard")).toHaveCount(0)
    await app.screenshot("org-a-session-on-org-b-host")
  })

  test("a browser-set org slug header does not switch org A's pages to org B", async ({ app, browser }) => {
    await app.open(`${orgOrigin(ORG_A)}/health`)

    // The org portal BFF derives the org from the host; a browser header must not change its answer.
    // Both orgs get an org_staff member, so a read switched to org B would list org B's membership.
    const staffA = await orgStaffSession(orgIdA, ORG_A)
    const staffB = await orgStaffSession(orgIdB, ORG_B)
    await browser.setCookies([{ name: "aiw-staff-session", value: staffA.token, url: orgOrigin(ORG_A) }])
    const staff = await browser.evaluate(async (orgB: string) => {
      const read = async (headers: Record<string, string>) => {
        const response = await fetch("/api/org-portal/staff", { headers })
        return { status: response.status, body: await response.json() }
      }
      return { plain: await read({}), spoofed: await read({ "x-aiw-org-slug": orgB }) }
    }, ORG_B)
    expect(staff.plain.status).toBe(200)
    expect(staff.plain.body.items.map((item: { membership_id: string }) => item.membership_id)).toEqual([staffA.membershipId])
    expect(staff.spoofed.status).toBe(200)
    expect(staff.spoofed.body).toEqual(staff.plain.body)
    expect(JSON.stringify(staff.spoofed.body)).not.toContain(staffB.membershipId)
  })

  test("a candidate URL ignores another session's bearer and retired cookie names", async ({ app, browser }) => {
    const requestedId = `candidate-a-${RUN}`
    const otherId = `candidate-b-${RUN}`
    const requestedNames = assessmentSessionCookieNames(requestedId)
    const otherNames = assessmentSessionCookieNames(otherId)
    // A bearer in either wrong namespace must stop at the missing-token gate.
    const legacyTokenName = requestedNames.token.slice(0, -`.${requestedId}`.length)
    await browser.setCookies([
      { name: otherNames.token, value: "other-session-token", url: PLATFORM_ORIGIN },
      { name: legacyTokenName, value: "retired-session-token", url: PLATFORM_ORIGIN },
    ])
    await app.open(PLATFORM_ORIGIN + "/health")
    const result = await browser.evaluate(async (id: string) => {
      const response = await fetch(`/api/candidate/${id}/workspace/artifacts`)
      return { status: response.status, body: await response.json() }
    }, requestedId)
    expect(result.status).toBe(401)
    expect(result.body).toEqual({ detail: "Reopen your emailed assessment link." })
  })

})
