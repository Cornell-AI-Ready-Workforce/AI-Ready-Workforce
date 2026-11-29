import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"

const ROLE_OPTIONS = [
  { value: "admin", label: "Org admin" },
  { value: "hiring_manager", label: "Hiring manager" },
] as const

function RoleSelect({ disabled = false }: { disabled?: boolean }) {
  return (
    <Select
      name="role"
      defaultValue="hiring_manager"
      disabled={disabled}
      items={ROLE_OPTIONS}
    >
      <SelectTrigger aria-label="Role">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {ROLE_OPTIONS.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

describe("Select primitive", () => {
  it("renders the selected item label while submitting its machine value", () => {
    const { container } = render(<RoleSelect />)

    const trigger = screen.getByRole("combobox", { name: "Role" })
    const hiddenInput = container.querySelector<HTMLInputElement>('input[name="role"]')

    expect(trigger).toHaveTextContent("Hiring manager")
    expect(trigger).not.toHaveTextContent("hiring_manager")
    expect(hiddenInput).toHaveValue("hiring_manager")
  })

  it("carries disabled state to the trigger and hidden form control", () => {
    const { container } = render(<RoleSelect disabled />)

    expect(screen.getByRole("combobox", { name: "Role" })).toBeDisabled()
    expect(container.querySelector('input[name="role"]')).toBeDisabled()
  })
})
