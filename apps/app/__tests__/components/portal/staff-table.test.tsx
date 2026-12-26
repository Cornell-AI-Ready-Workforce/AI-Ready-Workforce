import { render, screen, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, describe, expect, it, vi } from "vitest"

import { StaffTable, type StaffMember, type StaffTableProps } from "@/components/portal/staff-table"
const MEMBERS: StaffMember[] = [
  {
    email: "dana.whitfield@acme.example",
    roleLabel: "Org admin",
    status: "active",
    lastSignIn: "Sep 30, 2026",
  },
  {
    email: "priya.raman@acme.example",
    roleLabel: "Staff",
    status: "pending",
    lastSignIn: null,
  },
  {
    email: "tom.okafor@acme.example",
    roleLabel: "Staff",
    status: "expired",
    lastSignIn: null,
  },
  {
    email: "sam.ortiz@acme.example",
    roleLabel: "Staff",
    status: "disabled",
    lastSignIn: null,
  },
]

const LINK = {
  email: "priya.raman@acme.example",
  url: "https://acme.ai-ready-workforce.ai.cornell.edu/setup/k3F9qTzW7mYp2RbN8xVc4L",
  expires: "Oct 7, 2026, 2:20 PM UTC",
}

function props(overrides: Partial<StaffTableProps> = {}): StaffTableProps {
  return {
    members: MEMBERS,
    emailDomain: "acme.example",
    addForm: null,
    onCancelAdd: vi.fn(),
    onSubmitAdd: vi.fn(),
    setupLink: null,
    onDismissSetupLink: vi.fn(),
    onNewSetupLink: vi.fn(),
    onDisable: vi.fn(),
    ...overrides,
  }
}

function row(email: string) {
  return screen.getByRole("row", { name: new RegExp(`^${email.replace(/\./g, "\\.")}`) })
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("StaffTable", () => {
  it("takes the wide shared columns only next to the other organization tables", () => {
    const { rerender } = render(<StaffTable {...props()} />)
    expect(screen.getByRole("table")).toHaveClass("min-w-[720px]")
    expect(screen.getByRole("table")).not.toHaveClass("table-fixed")

    rerender(<StaffTable {...props({ sharedColumns: true })} />)
    expect(screen.getByRole("table")).toHaveClass("min-w-[920px]", "table-fixed")
  })

  it("offers setup-link and disable actions on every account except disabled ones", () => {
    render(<StaffTable {...props()} />)

    for (const email of ["dana.whitfield@acme.example", "priya.raman@acme.example", "tom.okafor@acme.example"]) {
      expect(within(row(email)).getByRole("button", { name: "New setup link" })).toBeInTheDocument()
      expect(within(row(email)).getByRole("button", { name: "Disable" })).toBeInTheDocument()
    }
    expect(within(row("sam.ortiz@acme.example")).queryByRole("button")).toBeNull()
  })

  it("offers no Disable on the signed-in member's own row", () => {
    render(<StaffTable {...props({ selfEmail: "dana.whitfield@acme.example" })} />)

    expect(within(row("dana.whitfield@acme.example")).getByRole("button", { name: "New setup link" })).toBeInTheDocument()
    expect(within(row("dana.whitfield@acme.example")).queryByRole("button", { name: "Disable" })).toBeNull()
    expect(within(row("priya.raman@acme.example")).getByRole("button", { name: "Disable" })).toBeInTheDocument()
  })

  it("matches the signed-in member's row whatever the email case", () => {
    render(<StaffTable {...props({ selfEmail: "Dana.Whitfield@ACME.example" })} />)

    expect(within(row("dana.whitfield@acme.example")).queryByRole("button", { name: "Disable" })).toBeNull()
  })

  it("has no actions, form or setup link in read-only mode", () => {
    render(<StaffTable {...props({ readOnly: true, addForm: {}, setupLink: LINK })} />)

    for (const member of MEMBERS) {
      expect(within(row(member.email)).queryByRole("button")).toBeNull()
    }
    expect(screen.queryByLabelText("Work email")).toBeNull()
    expect(screen.queryByLabelText("Setup link")).toBeNull()
  })

  it("switches Copy to Copied once the setup link is on the clipboard", async () => {
    const user = userEvent.setup()
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } })
    render(<StaffTable {...props({ setupLink: LINK })} />)

    expect(screen.getByLabelText("Setup link")).toHaveValue(LINK.url)
    expect(screen.getByText("Shown once")).toBeInTheDocument()
    expect(screen.getByText(`Expires ${LINK.expires}`)).toBeInTheDocument()

    await user.click(screen.getByRole("button", { name: "Copy" }))

    expect(writeText).toHaveBeenCalledWith(LINK.url)
    expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument()
  })

  it("keeps Copy, selects the link and announces the failure when the clipboard refuses", async () => {
    const user = userEvent.setup()
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText: vi.fn().mockRejectedValue(new Error("denied")) } })
    render(<StaffTable {...props({ setupLink: LINK })} />)

    await user.click(screen.getByRole("button", { name: "Copy" }))

    const input = screen.getByLabelText<HTMLInputElement>("Setup link")
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Copied" })).toBeNull()
    expect([input.selectionStart, input.selectionEnd]).toEqual([0, LINK.url.length])
    const alert = screen.getByRole("alert")
    expect(alert).toHaveTextContent("Copy failed. Copy the selected link by hand.")
    expect(input).toHaveAccessibleDescription("Copy failed. Copy the selected link by hand.")
  })

  it("shows the running state on Disable for that row only while it runs", () => {
    render(<StaffTable {...props({ pendingDisableEmail: "priya.raman@acme.example" })} />)

    const running = within(row("priya.raman@acme.example")).getByRole("button", { name: "Disable" })
    expect(running).toBeDisabled()
    expect(running).toHaveAttribute("aria-busy", "true")
    expect(within(row("dana.whitfield@acme.example")).getByRole("button", { name: "Disable" })).toBeEnabled()
  })

  it("shows the running state on Create setup link while the link is created", () => {
    render(<StaffTable {...props({ addForm: { pending: true } })} />)

    const submit = screen.getByRole("button", { name: /Create setup link/ })
    expect(submit).toBeDisabled()
    expect(submit).toHaveAttribute("aria-busy", "true")
  })
})
