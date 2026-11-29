import { render } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

const { notFoundMock } = vi.hoisted(() => ({
  notFoundMock: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND")
  }),
}))

vi.mock("next/navigation", () => ({
  notFound: notFoundMock,
}))

import DevLayout from "@/app/dev/layout"

afterEach(() => {
  notFoundMock.mockClear()
  vi.unstubAllEnvs()
})

describe("/dev production guard", () => {
  it("renders the whole dev tree outside production", () => {
    vi.stubEnv("NODE_ENV", "development")

    const { getByTestId } = render(
      <DevLayout>
        <div data-testid="dev-child">visible</div>
      </DevLayout>,
    )

    expect(getByTestId("dev-child")).toBeInTheDocument()
    expect(notFoundMock).not.toHaveBeenCalled()
  })

  it("returns not found for the whole dev tree in production", () => {
    vi.stubEnv("NODE_ENV", "production")

    expect(() =>
      render(
        <DevLayout>
          <div>hidden</div>
        </DevLayout>,
      ),
    ).toThrow("NEXT_NOT_FOUND")
    expect(notFoundMock).toHaveBeenCalled()
  })
})
