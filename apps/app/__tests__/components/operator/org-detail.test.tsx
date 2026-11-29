import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { OrgDetailHeader } from "@/components/operator/ops-organization-detail"

describe("OrgDetailHeader", () => {
  const props = {
    name: "Northwind Health", organizationsHref: "/operator", host: "northwind.example", emailDomain: "northwind.org",
    created: "Sep 12, 2026", researchHref: "#research", onEnter: vi.fn(),
  }

  it("shows the organization status and opens the edit dialog", () => {
    const onEdit = vi.fn()
    render(<OrgDetailHeader {...props} status="suspended" onEdit={onEdit} />)
    expect(screen.getByText("Suspended")).toBeInTheDocument()
    screen.getByRole("button", { name: "Edit organization" }).click()
    expect(onEdit).toHaveBeenCalledOnce()
  })

  it("offers no edit when the read returned no status", () => {
    render(<OrgDetailHeader {...props} status={null} />)
    expect(screen.queryByRole("button", { name: "Edit organization" })).toBeNull()
  })
})
