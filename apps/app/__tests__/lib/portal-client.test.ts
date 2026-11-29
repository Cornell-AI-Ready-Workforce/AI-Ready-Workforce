import { describe, expect, it } from "vitest"

import { PortalRequestError, portalErrorMessage } from "@/lib/portal-client"

describe("portalErrorMessage", () => {
  it("shows the BFF's organization status sentence for an inactive organization", () => {
    expect(portalErrorMessage(new PortalRequestError(403, "organization_suspended", "Organization is suspended"))).toBe("Organization is suspended")
    expect(portalErrorMessage(new PortalRequestError(403, "organization_archived", "Organization is archived"))).toBe("Organization is archived")
  })

  it("keeps other 403 refusals generic", () => {
    expect(portalErrorMessage(new PortalRequestError(403, "forbidden", "Request not allowed"))).toBe("You don't have access to do this.")
  })
})
