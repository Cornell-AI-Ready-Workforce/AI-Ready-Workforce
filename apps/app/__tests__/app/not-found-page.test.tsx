import { render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { mockHeaders, mockCookies } = vi.hoisted(() => ({ mockHeaders: vi.fn(), mockCookies: vi.fn() }))

vi.mock("next/headers", () => ({ headers: mockHeaders, cookies: mockCookies }))
// The page streams the async action behind Suspense, which client React cannot
// render; the action's own cases call the real component below.
vi.mock("@/app/not-found-dashboard-action", () => ({ default: () => null }))
// The image object that Next's bundler gives a static import; Vitest gives a plain path.
vi.mock("@/public/brand/logo.png", () => ({
  default: { src: "/_next/static/media/logo.0123456789abc.png", width: 172, height: 172 },
}))

import NotFound, { metadata } from "@/app/not-found"

const { default: NotFoundDashboardAction } = await vi.importActual<typeof import("@/app/not-found-dashboard-action")>(
  "@/app/not-found-dashboard-action",
)

function cookieStore(names: string[]) {
  return { has: (name: string) => names.includes(name) }
}

async function renderAction(headerInit: Record<string, string>, cookieNames: string[]) {
  mockHeaders.mockResolvedValue(new Headers(headerInit))
  mockCookies.mockResolvedValue(cookieStore(cookieNames))
  render(<>{await NotFoundDashboardAction()}</>)
}

describe("not-found page", () => {
  beforeEach(() => {
    mockHeaders.mockReset()
    mockCookies.mockReset()
  })

  it("shows the approved 404 copy", () => {
    render(<NotFound />)

    expect(metadata.title).toBe("Page not found · AI-Ready Workforce")
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("We cannot find this page")
    expect(
      screen.getByText("Check the address that you received. If you think that this is an error, contact the administrator."),
    ).toBeInTheDocument()
    expect(screen.getByText("Error 404")).toBeInTheDocument()
  })

  it("loads its logo from a path that every host serves", () => {
    // An unknown or missing organization host answers /brand/* with a 404; proxy.ts skips /_next/static.
    const { container } = render(<NotFound />)

    expect(container.innerHTML).not.toContain("/brand/")
    expect(container.querySelector("img")?.getAttribute("src")).toMatch(/^\/_next\/static\//)
  })

  it("links to the dashboard on a verified organization host with a staff session", async () => {
    await renderAction({ "x-aiw-org-slug": "acme" }, ["aiw-staff-session"])

    expect(screen.getByRole("link", { name: "Go to dashboard" })).toHaveAttribute("href", "/dashboard")
  })

  it.each([
    ["no organization header", {}, ["aiw-staff-session"]],
    ["no staff session cookie", { "x-aiw-org-slug": "acme" }, ["aiw-staff-org-slug"]],
    ["neither", {}, []],
  ])("shows no action with %s", async (_label, headerInit: Record<string, string>, cookieNames: string[]) => {
    await renderAction(headerInit, cookieNames)

    expect(screen.queryByRole("link")).not.toBeInTheDocument()
  })
})
