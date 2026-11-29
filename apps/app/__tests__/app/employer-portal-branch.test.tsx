import { render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

const m = vi.hoisted(() => ({ usesOrgPortal: vi.fn() }))
vi.mock("next/server", () => ({ connection: vi.fn(async () => undefined) }))
vi.mock("@/lib/org-portal-mode", () => ({ usesOrgPortal: m.usesOrgPortal }))

import EmployerLayout from "@/app/(employer)/layout"

describe("employer portal", () => {
  it("serves the organization portal", async () => {
    m.usesOrgPortal.mockResolvedValue(true)
    render(await EmployerLayout({ children: <p>Portal page</p> }))
    expect(screen.getByText("Portal page")).toBeInTheDocument()
  })

  it("does not serve the retired console", async () => {
    m.usesOrgPortal.mockResolvedValue(false)
    await expect(EmployerLayout({ children: <p>Legacy page</p> })).rejects.toThrow("NEXT_HTTP_ERROR_FALLBACK;404")
  })
})
