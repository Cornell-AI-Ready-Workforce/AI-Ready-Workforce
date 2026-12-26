import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { DashboardStatusList } from "@/components/portal/dashboard-breakdown"

const value = (label: string) => screen.getByText(label, { selector: "dt" }).nextElementSibling?.textContent

describe("DashboardStatusList", () => {
  it("shows each status as a count and a share of the links issued, then the total", () => {
    render(<DashboardStatusList status={{ notStarted: 94, inProgress: 47, completed: 271, linksIssued: 412 }} />)

    expect(value("Not started")).toBe("23%94")
    expect(value("In progress")).toBe("11%47")
    expect(value("Completed")).toBe("66%271")
    expect(value("Links issued")).toBe("412")
  })

  it("shows no share when no links are issued", () => {
    render(<DashboardStatusList status={{ notStarted: 0, inProgress: 0, completed: 0, linksIssued: 0 }} />)

    expect(value("Completed")).toBe("—0")
  })
})
