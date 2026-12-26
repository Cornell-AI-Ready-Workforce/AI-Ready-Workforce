import { act, render, screen } from "@testing-library/react"
import { useTransition } from "react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"

const { router } = vi.hoisted(() => ({ router: { refresh: vi.fn() } }))
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/dashboard" }))
vi.mock("@/components/brand-mark", () => ({ BrandMark: () => null }))

import { OrgPortalDashboardUnavailable, OrgPortalShell, OrgPortalTeam } from "@/components/portal/org-portal"

const originalLocation = window.location

afterEach(() => {
  vi.unstubAllGlobals()
  Object.defineProperty(window, "location", { value: originalLocation, writable: true })
})

describe("OrgPortalShell", () => {
  it("signs out through the BFF with a full load of sign-in", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 204 }))
    const replace = vi.fn()
    vi.stubGlobal("fetch", fetchMock)
    Object.defineProperty(window, "location", { value: { ...originalLocation, replace }, writable: true })
    render(
      <OrgPortalShell orgName="Acme" email="sam.ortiz@acme.example" role="org_admin" page="dashboard">
        <p>Body</p>
      </OrgPortalShell>,
    )

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }))

    expect(fetchMock).toHaveBeenCalledWith("/api/staff-auth/session", expect.objectContaining({ method: "DELETE" }))
    expect(replace).toHaveBeenCalledWith("/sign-in")
  })

  it("breaks a long sidebar email only before the @", () => {
    const { container } = render(
      <OrgPortalShell orgName="Acme" email="sam.ortiz@acme.example" role="org_admin" page="dashboard">
        <p>Body</p>
      </OrgPortalShell>,
    )

    const breaks = [...container.querySelectorAll("wbr")]
    expect(breaks).toHaveLength(1)
    expect(breaks[0].parentElement?.textContent).toBe("sam.ortiz@acme.example")
    expect(breaks[0].nextSibling?.textContent).toMatch(/^@/)
  })
})

describe("OrgPortalTeam", () => {
  it("explains a last-admin disable rejection", async () => {
    const fetchMock = vi.fn(async () =>
      Response.json({ code: "last_org_admin", detail: "Rejected", request_id: "r1" }, { status: 409 }),
    )
    vi.stubGlobal("fetch", fetchMock)
    render(
      <OrgPortalTeam
        members={[{ membership_id: "m2", email: "priya.raman@acme.example", role: "org_admin", status: "active", last_signed_in_at: null }]}
        emailDomain="acme.example"
        canManage
        selfEmail="sam.ortiz@acme.example"
      />,
    )

    await userEvent.click(screen.getByRole("button", { name: "Disable" }))

    expect(await screen.findByText("Add another org admin before you disable this one.")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith("/api/org-portal/staff/m2/disable", expect.objectContaining({ method: "POST" }))
  })
})

describe("OrgPortalDashboardUnavailable", () => {
  it("shows Try again as running until the router refresh settles", async () => {
    let settle = () => {}
    const refreshed = new Promise<void>((resolve) => {
      settle = resolve
    })
    // Next runs a refresh as a router transition; model it as an async action that the
    // component's transition waits on.
    function Harness() {
      const [, startRouterTransition] = useTransition()
      router.refresh.mockImplementation(() => startRouterTransition(() => refreshed))
      return <OrgPortalDashboardUnavailable status={503} />
    }
    const user = userEvent.setup()
    render(<Harness />)

    await user.click(screen.getByRole("button", { name: "Try again" }))

    expect(router.refresh).toHaveBeenCalledTimes(1)
    expect(screen.getByRole("button", { name: "Try again" })).toBeDisabled()
    expect(screen.getByRole("button", { name: "Try again" })).toHaveAttribute("aria-busy", "true")
    await act(async () => {
      settle()
      await refreshed
    })
    expect(screen.getByRole("button", { name: "Try again" })).toBeEnabled()
  })
})
