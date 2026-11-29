import { afterEach, describe, expect, it } from "vitest"

import {
  EMPLOYER_ROUTE_PREFIXES,
  buildOrgAppUrl,
  buildPlatformAppUrl,
  isEmployerPath,
  resolveAiwHost,
} from "@/lib/org-host"

const originalBaseDomain = process.env.AIW_APP_BASE_DOMAIN

afterEach(() => {
  if (originalBaseDomain === undefined) {
    delete process.env.AIW_APP_BASE_DOMAIN
  } else {
    process.env.AIW_APP_BASE_DOMAIN = originalBaseDomain
  }
})

describe("resolveAiwHost", () => {
  it("treats localhost as the platform host", () => {
    expect(resolveAiwHost("localhost:3000")).toEqual({
      kind: "platform",
      hostname: "localhost",
      port: "3000",
      orgSlug: null,
      baseHostname: "localhost",
    })
  })

  it("treats org-slug.localhost as an organization host", () => {
    expect(resolveAiwHost("acme.localhost:3000")).toEqual({
      kind: "organization",
      hostname: "acme.localhost",
      port: "3000",
      orgSlug: "acme",
      baseHostname: "localhost",
    })
  })

  it("uses the configured production base domain", () => {
    process.env.AIW_APP_BASE_DOMAIN = "aiw.test"

    expect(resolveAiwHost("acme.aiw.test")).toEqual({
      kind: "organization",
      hostname: "acme.aiw.test",
      port: null,
      orgSlug: "acme",
      baseHostname: "aiw.test",
    })
    expect(resolveAiwHost("aiw.test")).toEqual({
      kind: "platform",
      hostname: "aiw.test",
      port: null,
      orgSlug: null,
      baseHostname: "aiw.test",
    })
  })

  it.each([
    ["app.ai-ready-workforce.ai.cornell.edu", "platform", null],
    ["api.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["rf.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["api.rf.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["acme.ai-ready-workforce.ai.cornell.edu", "organization", "acme"],
    ["ACME.AI-READY-WORKFORCE.AI.CORNELL.EDU.:8443", "organization", "acme"],
    ["operator.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["acme.app.ai-ready-workforce.ai.cornell.edu", "organization", "acme"],
    ["foo_bar.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["xn--abc.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["-x.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["x-.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    [`${"x".repeat(64)}.ai-ready-workforce.ai.cornell.edu`, "unknown", null],
    ["foo_bar.app.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["foo_bar.localhost:3000", "unknown", null],
    [`${"x".repeat(64)}.test:3000`, "unknown", null],
    ["foo-bar.ai-ready-workforce.ai.cornell.edu", "organization", "foo-bar"],
    [`${"x".repeat(63)}.ai-ready-workforce.ai.cornell.edu`, "organization", "x".repeat(63)],
    ["www.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["mail.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["ops.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["nested.acme.ai-ready-workforce.ai.cornell.edu", "unknown", null],
    ["acme.ai-ready-workforce.ai.cornell.edu.evil.test", "unknown", null],
    ["acme.example.com", "unknown", null],
    ["localhost:3000", "platform", null],
    ["127.0.0.1:3000", "platform", null],
    ["acme.localhost:3000", "organization", "acme"],
    ["acme.test:3000", "organization", "acme"],
    ["api.localhost:3000", "unknown", null],
    ["rf.test:3000", "unknown", null],
    ["app.app.ai-ready-workforce.ai.cornell.edu", "unknown", null],
  ])("resolves %s as %s", (hostname, kind, orgSlug) => {
    process.env.AIW_APP_BASE_DOMAIN = "app.ai-ready-workforce.ai.cornell.edu"
    expect(resolveAiwHost(hostname)).toMatchObject({ kind, orgSlug })
  })
})

describe("org host URL builders", () => {
  it.each([
    "acme.ai-ready-workforce.ai.cornell.edu:8443",
    "acme.app.ai-ready-workforce.ai.cornell.edu:8443",
  ])("builds short org URLs and preserves the platform URL from %s", (currentHost) => {
    process.env.AIW_APP_BASE_DOMAIN = "app.ai-ready-workforce.ai.cornell.edu"
    expect(buildOrgAppUrl({ orgSlug: "cc", currentHost, protocol: "https", pathname: "/dashboard" }))
      .toBe("https://cc.ai-ready-workforce.ai.cornell.edu:8443/dashboard")
    expect(buildPlatformAppUrl({ currentHost, protocol: "https", pathname: "/tryout" }))
      .toBe("https://app.ai-ready-workforce.ai.cornell.edu:8443/tryout")
  })

  it("builds an org-bound app URL on localhost", () => {
    const searchParams = new URLSearchParams({ next: "/dashboard" })
    expect(
      buildOrgAppUrl({
        orgSlug: "acme",
        currentHost: "localhost:3000",
        pathname: "/dev/complete-login",
        searchParams,
      }),
    ).toBe("http://acme.localhost:3000/dev/complete-login?next=%2Fdashboard")
  })

  it("canonicalizes 127.0.0.1 to localhost for org-bound app URLs", () => {
    const searchParams = new URLSearchParams({ next: "/dashboard" })
    expect(
      buildOrgAppUrl({
        orgSlug: "acme",
        currentHost: "127.0.0.1:3000",
        pathname: "/dev/complete-login",
        searchParams,
      }),
    ).toBe("http://acme.localhost:3000/dev/complete-login?next=%2Fdashboard")
  })

  it("builds a platform URL from an org host", () => {
    const searchParams = new URLSearchParams({ next: "/dashboard" })
    expect(
      buildPlatformAppUrl({
        currentHost: "acme.localhost:3000",
        pathname: "/dev",
        searchParams,
      }),
    ).toBe("http://localhost:3000/dev?next=%2Fdashboard")
  })
})

describe("isEmployerPath", () => {
  it("pins the complete employer route set", () => {
    expect(EMPLOYER_ROUTE_PREFIXES).toEqual(["/dashboard", "/team"])
  })

  it("matches org-bound staff routes", () => {
    expect(isEmployerPath("/dashboard")).toBe(true)
    expect(isEmployerPath("/team")).toBe(true)
    expect(isEmployerPath("/review-queue/detail")).toBe(false)
    expect(isEmployerPath("/assessments")).toBe(false)
    expect(isEmployerPath("/assessments/summary")).toBe(false)
    expect(isEmployerPath("/assessments/export")).toBe(false)
  })

  it("leaves public or platform routes alone", () => {
    expect(isEmployerPath("/dev")).toBe(false)
    expect(isEmployerPath("/practice")).toBe(false)
    expect(isEmployerPath("/assessment/start")).toBe(false)
    expect(isEmployerPath("/session/session_123/feedback")).toBe(false)
  })
})
