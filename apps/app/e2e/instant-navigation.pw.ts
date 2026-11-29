import { expect, test } from "@playwright/test"

// Retired and organization-only routes must not exist on the platform host.
// The gate sends real HTTP requests, so it checks the status and redirect the
// server returns, not what a browser renders.
for (const route of [
  "/assessments", "/assessments/summary?run=retired", "/assessments/export?run=retired",
  "/cases", "/cases/retired", "/generator", "/generator/retired",
  "/cohorts", "/candidates", "/reports", "/reports/retired",
  "/review-queue", "/review-queue/retired", "/calibration", "/governance", "/ops/release",
  "/invites/accept", "/sso/retired/start", "/sso/retired/callback",
  "/dev", "/dev/complete-login", "/dev/preview/cohort-dashboard/0",
  "/dashboard", "/team",
]) {
  test(`retired or organization-only route ${route} returns 404 on the platform host`, async ({ request }) => {
    const response = await request.get(route, { maxRedirects: 0 })
    expect(response.status()).toBe(404)
    expect(response.headers().location).toBeUndefined()
  })
}

for (const route of [
  "/dev/actions/login", "/dev/actions/bootstrap", "/dev/actions/use-demo-org",
  "/dev/actions/cleanup-orgs", "/dev/complete-login", "/session/actions/logout",
  "/team/actions/create-invite", "/team/actions/revoke-invite", "/team/actions/send-invite",
  "/team/actions/update-member", "/invites/actions/accept",
]) {
  test(`retired mutation ${route} returns 404`, async ({ request }) => {
    const response = await request.post(route, { maxRedirects: 0 })
    expect(response.status()).toBe(404)
  })
}
