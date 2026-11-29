import { render } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

const { notFoundMock } = vi.hoisted(() => ({ notFoundMock: vi.fn(() => { throw new Error("NEXT_NOT_FOUND") }) }))

vi.mock("next/navigation", () => ({
  notFound: notFoundMock,
}))

import DevPreviewLayout from "@/app/dev/preview/layout"

afterEach(() => {
  notFoundMock.mockClear()
  vi.unstubAllEnvs()
})

describe("/dev/preview layout guard", () => {
  it("renders children in development", () => {
    vi.stubEnv("NODE_ENV", "development")
    const { getByTestId } = render(
      <DevPreviewLayout>
        <div data-testid="preview-child">visible</div>
      </DevPreviewLayout>,
    )
    expect(getByTestId("preview-child")).toBeInTheDocument()
    expect(notFoundMock).not.toHaveBeenCalled()
  })

  it("calls notFound() in production", () => {
    vi.stubEnv("NODE_ENV", "production")
    expect(() =>
      render(
        <DevPreviewLayout>
          <div data-testid="preview-child">should never render</div>
        </DevPreviewLayout>,
      ),
    ).toThrow("NEXT_NOT_FOUND")
    expect(notFoundMock).toHaveBeenCalled()
  })
})
