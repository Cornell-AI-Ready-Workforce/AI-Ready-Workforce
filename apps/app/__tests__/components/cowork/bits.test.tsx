import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { CopyIcon } from "lucide-react"
import { describe, expect, it, vi } from "vitest"

import { IconButton } from "@/components/candidate/cowork/bits"

describe("Cowork atom exports", () => {

  it("renders the icon button as an accessible button control", async () => {
    const user = userEvent.setup()
    const onClick = vi.fn()

    render(<IconButton icon={<CopyIcon />} label="Copy message" onClick={onClick} />)

    const button = screen.getByRole("button", { name: "Copy message" })
    expect(button).toHaveAttribute("type", "button")
    expect(button).toHaveAttribute("title", "Copy message")

    await user.click(button)

    expect(onClick).toHaveBeenCalledTimes(1)
  })
})
