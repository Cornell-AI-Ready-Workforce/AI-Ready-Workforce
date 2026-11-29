import { render } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { BrandMark } from "@/components/brand-mark"

describe("BrandMark", () => {
  it("serves the local logo directly without the production image optimizer", () => {
    const { container } = render(<BrandMark />)

    expect(container.querySelector("img")).toHaveAttribute("src", "/brand/logo.png")
  })
})
