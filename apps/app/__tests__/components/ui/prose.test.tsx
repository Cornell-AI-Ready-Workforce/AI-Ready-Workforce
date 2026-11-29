import { render, screen } from "@testing-library/react"

import { Prose } from "@/components/ui/prose"

describe("Cowork Prose", () => {
  it("renders headings, list items, bold text, and inline code", () => {
    render(
      <Prose
        body={[
          "## Next steps",
          "1. **Review** the `change_set`",
          "2. Ship the update",
        ].join("\n")}
      />,
    )

    expect(screen.getByRole("heading", { name: "Next steps" })).toBeInTheDocument()
    expect(screen.getByText("Review")).toBeInTheDocument()
    expect(screen.getByText("change_set")).toBeInTheDocument()
    expect(screen.getByText("Ship the update")).toBeInTheDocument()
  })
})
