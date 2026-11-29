import { render, screen } from "@testing-library/react"

import { AssistantMessageMarkdown } from "@/components/ui/assistant-message-markdown"

describe("AssistantMessageMarkdown", () => {
  it("renders inline emphasis, lists, and fenced code blocks", () => {
    render(
      <AssistantMessageMarkdown
        content={[
          "# Summary",
          "- **Query** the eligible rows",
          "",
          "```sql",
          "select 1",
          "```",
        ].join("\n")}
      />,
    )

    expect(screen.getByRole("heading", { name: "Summary" })).toBeInTheDocument()
    expect(screen.getByText("Query")).toBeInTheDocument()
    expect(screen.getByText("select 1")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Copy code" })).toBeInTheDocument()
  })

  it("renders a fence the model indented inside a numbered list", () => {
    render(
      <AssistantMessageMarkdown
        content={["1. Code:", "   ```python", "   print('x')", "   ```"].join("\n")}
      />,
    )

    expect(screen.getByText("1. Code:")).toBeInTheDocument()
    const code = screen.getByText("print('x')")
    expect(code.tagName).toBe("CODE")
    expect(code.textContent).toBe("print('x')")
    expect(screen.getByRole("button", { name: "Copy code" })).toBeInTheDocument()
  })

  it("renders indented bullets with inline emphasis", () => {
    render(
      <AssistantMessageMarkdown content="  * **Priya Raghavan Availability:** — details" />,
    )

    const label = screen.getByText("Priya Raghavan Availability:")
    expect(label.tagName).toBe("STRONG")
    expect(label.closest("li")).toHaveClass("ml-8", "list-disc")
    expect(label.closest("p")).toBeNull()
  })

  it("increases nested bullet margins and clamps them at depth three", () => {
    render(
      <AssistantMessageMarkdown
        content={[
          "    - Four spaces",
          "        - Eight spaces",
          "            - Twelve spaces",
          "                - Sixteen spaces",
        ].join("\n")}
      />,
    )

    expect(screen.getByText("Four spaces").closest("li")).toHaveClass("ml-12", "list-disc")
    expect(screen.getByText("Eight spaces").closest("li")).toHaveClass("ml-16", "list-disc")
    expect(screen.getByText("Twelve spaces").closest("li")).toHaveClass("ml-16", "list-disc")
    expect(screen.getByText("Sixteen spaces").closest("li")).toHaveClass("ml-16", "list-disc")
  })

  it("continues parsing after an inline marker fails its guard", () => {
    render(
      <AssistantMessageMarkdown
        content={["| Value | Note |", "| --- | --- |", "| * leading asterisk then **bold** text | x |"].join("\n")}
      />,
    )

    const bold = screen.getByText("bold")
    const cell = bold.closest("td")
    expect(cell).toHaveTextContent("* leading asterisk then bold text")
    expect(cell?.querySelector("em")).toBeNull()
    expect(bold.tagName).toBe("STRONG")
  })

  it("keeps spaced multiplication markers plain", () => {
    const { container } = render(<AssistantMessageMarkdown content="2 * 3 * 4" />)

    expect(container).toHaveTextContent("2 * 3 * 4")
    expect(container.querySelector("strong, em")).toBeNull()
  })

  it("keeps top-level dash and asterisk bullets unchanged", () => {
    render(<AssistantMessageMarkdown content={["- Dash", "* Asterisk"].join("\n")} />)

    expect(screen.getByText("Dash").closest("li")).toHaveClass("ml-4", "list-disc")
    expect(screen.getByText("Asterisk").closest("li")).toHaveClass("ml-4", "list-disc")
  })

  it("keeps mixed strong and italic emphasis unchanged", () => {
    render(<AssistantMessageMarkdown content="**bold** mid *ital*" />)

    expect(screen.getByText("bold").tagName).toBe("STRONG")
    expect(screen.getByText("ital").tagName).toBe("EM")
  })
})
