import { afterEach, describe, expect, it, vi } from "vitest"

const request = vi.hoisted(() => ({ host: "localhost:3024" }))
vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }))
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: request.host }) }))

import OperatorOrganizationPage from "@/app/(operator)/operator/organizations/[id]/page"
import OperatorOrganizationResearchPage from "@/app/(operator)/operator/organizations/[id]/research/page"
import OperatorPage from "@/app/(operator)/operator/page"
import { OperatorConsole } from "@/components/operator/operator-console"
import { OpsOrganizationScreen } from "@/components/operator/ops-portal"
import { OpsOrganizationsScreen } from "@/components/operator/ops-organizations-screen"

const params = Promise.resolve({ id: "org_ilr" })

afterEach(() => {
  request.host = "localhost:3024"
  vi.unstubAllEnvs()
})

describe("operator routes", () => {
  it("serves the organizations list with the org host base resolved from the request host", async () => {
    const page = await OperatorPage()

    expect(page.type).toBe(OpsOrganizationsScreen)
    expect(page.props).toEqual({ orgHostBase: "localhost:3024" })
  })

  it("resolves a deployed org host base on the server", async () => {
    vi.stubEnv("AIW_APP_BASE_DOMAIN", "app.ai-ready-workforce.ai.cornell.edu")
    request.host = "app.ai-ready-workforce.ai.cornell.edu"

    const page = await OperatorPage()

    expect(page.props).toEqual({ orgHostBase: "ai-ready-workforce.ai.cornell.edu" })
  })

  it("serves the org detail for the awaited organization id", async () => {
    const page = await OperatorOrganizationPage({ params })

    expect(page.type).toBe(OpsOrganizationScreen)
    expect(page.props).toEqual({ organizationId: "org_ilr", orgHostBase: "localhost:3024" })
  })

  it("keeps the legacy org detail on the research page", async () => {
    const page = await OperatorOrganizationResearchPage({ params })

    expect(page.type).toBe(OperatorConsole)
    expect(page.props).toEqual({ organizationId: "org_ilr" })
  })
})
