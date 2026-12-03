import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import { EditOrganizationDialog, type EntryState } from "@/components/operator/edit-organization-dialog"

const INITIAL = { name: "Northwind Health", emailDomain: "northwind.org", status: "active" as const }
const READY: EntryState = {
  state: "ready",
  runs: [{ id: "run-1", title: "Pilot wave 2" }],
  value: {
    study_entry_run_id: "run-1",
    open_entry_run_id: null,
    study_completion_redirect_url: "https://survey.example.org/end",
    study_completion_code: null,
  },
}
const CONFIRM = "Change the live entry. Qualtrics and Connect links use it."

async function renderDialog(entry: EntryState = READY) {
  const onSubmit = vi.fn()
  const view = render(<EditOrganizationDialog open onOpenChange={vi.fn()} initial={INITIAL} entry={entry} onSubmit={onSubmit} />)
  // The dialog moves focus to Close one frame after it opens; typing before that frame loses keys.
  await waitFor(() => expect(screen.getByRole("button", { name: "Close" })).toHaveFocus())
  return { ...view, onSubmit, user: userEvent.setup(), save: () => screen.getByRole("button", { name: "Save" }) }
}

describe("EditOrganizationDialog fields", () => {
  it("links a field error to its input and clears it on the next valid save", async () => {
    const { onSubmit, user, save } = await renderDialog()
    const domain = screen.getByLabelText("Allowed email domain")

    await user.clear(domain)
    await user.type(domain, "not a domain")
    await user.click(save())

    expect(onSubmit).not.toHaveBeenCalled()
    expect(domain).toHaveAttribute("aria-invalid", "true")
    expect(domain).toHaveAccessibleDescription("Enter a domain such as example.com.")
    expect(screen.getByLabelText("Name")).not.toHaveAttribute("aria-invalid")
    expect(screen.getByLabelText("Name")).not.toHaveAttribute("aria-describedby")

    await user.clear(domain)
    await user.type(domain, "northwind.com")
    await user.click(save())

    expect(onSubmit).toHaveBeenCalledWith({ organization: { allowed_email_domain: "northwind.com" }, entry: null })
    expect(domain).not.toHaveAttribute("aria-invalid")
    expect(screen.queryByText("Enter a domain such as example.com.")).toBeNull()
  })

  it("fills the entry fields when the entry loads after the dialog opens", async () => {
    const { rerender } = await renderDialog({ state: "loading" })
    expect(screen.queryByLabelText("Completion redirect URL")).toBeNull()

    rerender(<EditOrganizationDialog open onOpenChange={vi.fn()} initial={INITIAL} entry={READY} onSubmit={vi.fn()} />)

    expect(screen.getByLabelText("Completion redirect URL")).toHaveValue("https://survey.example.org/end")
    expect(screen.getByLabelText("Completion code")).toHaveValue("")
    expect(screen.queryByLabelText("Loading entry settings")).toBeNull()
  })

  it("treats an entry value that trims to the loaded value as unchanged", async () => {
    const { user, save } = await renderDialog()
    const redirect = screen.getByLabelText("Completion redirect URL")

    await user.type(redirect, "x")
    expect(screen.getByRole("checkbox", { name: CONFIRM })).toBeInTheDocument()
    expect(save()).toBeDisabled()

    await user.type(redirect, "{Backspace} ")
    expect(screen.queryByRole("checkbox", { name: CONFIRM })).toBeNull()
    expect(save()).toBeDisabled()
  })
})
