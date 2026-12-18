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

  // Models put a table on the line right after a bold label, with no blank line
  // between them, and bold the figures inside its cells.
  it("renders a pipe table that follows a bold label line as a table", () => {
    const { container } = render(
      <Prose
        body={[
          "Guide counts for the weekend:",
          "",
          "**Harbor Museum**",
          "| Shift | Visitors | Tour (12/guide) |",
          "| --- | --- | --- |",
          "| Fri–Sat | 48 | 30 visitors → **3** |",
          "| Sun | 51 | 33 visitors → **3** |",
          "",
          "- **Gift shop:** 1 clerk per day.",
        ].join("\n")}
      />,
    )

    expect(screen.getByText("Harbor Museum", { selector: "strong" })).toBeInTheDocument()
    expect(screen.getByRole("table")).toBeInTheDocument()
    expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
      "Shift",
      "Visitors",
      "Tour (12/guide)",
    ])
    expect(screen.getAllByRole("row")).toHaveLength(3)
    expect(screen.getByRole("cell", { name: "Sun" })).toBeInTheDocument()
    expect(screen.getByRole("cell", { name: "51" })).toHaveClass("text-right")
    expect(screen.getByRole("cell", { name: "33 visitors → 3" }).querySelector("strong")?.textContent).toBe("3")
    expect(container.textContent).not.toContain("|")
    expect(screen.getByRole("listitem")).toHaveTextContent("Gift shop: 1 clerk per day.")
  })

  it("aligns money, signed and placeholder number columns right and columns with letters left", () => {
    render(
      <Prose
        body={[
          "| Item | Cost | Change | Time | Due | Room | Status | Note |",
          "| --- | --- | --- | --- | --- | --- | --- | --- |",
          "| Paint | $1,250 | −5 | 3 h | 12 Jan | 12B | 2 servers short | – |",
          "| Brushes | $980 | – | 45 min | 3 Feb | 4A | Ready | – |",
        ].join("\n")}
      />,
    )

    for (const name of ["Cost", "Change"]) {
      expect(screen.getByRole("columnheader", { name })).toHaveClass("text-right")
    }
    for (const name of ["$1,250", "$980", "−5"]) {
      expect(screen.getByRole("cell", { name })).toHaveClass("text-right")
    }
    for (const name of ["Item", "Time", "Due", "Room", "Status", "Note"]) {
      expect(screen.getByRole("columnheader", { name })).toHaveClass("text-left")
    }
    for (const name of ["Paint", "3 h", "45 min", "12 Jan", "3 Feb", "12B", "4A", "2 servers short"]) {
      expect(screen.getByRole("cell", { name })).toHaveClass("text-left")
    }
  })
})
