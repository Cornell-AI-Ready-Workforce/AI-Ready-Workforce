import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import { EditOrganizationDialog, type EntryState } from "@/components/operator/edit-organization-dialog"

const INITIAL = { name: "Northwind Health", emailDomain: "northwind.org", status: "active" as const }
const RUNS = [
  { id: "run-1", title: "Pilot wave 2" },
  { id: "run-2", title: "Tryout" },
]
const READY: EntryState = {
  state: "ready",
  runs: RUNS,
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
  render(<EditOrganizationDialog open onOpenChange={vi.fn()} initial={INITIAL} entry={entry} onSubmit={onSubmit} />)
  // The dialog moves focus to Close one frame after it opens; typing before that frame loses keys.
  await waitFor(() => expect(screen.getByRole("button", { name: "Close" })).toHaveFocus())
  return { onSubmit, user: userEvent.setup(), save: () => screen.getByRole("button", { name: "Save" }) }
}

describe("EditOrganizationDialog", () => {
  it("keeps Save disabled until a value changes and sends only the changed fields", async () => {
    const { onSubmit, user, save } = await renderDialog()
    expect(save()).toBeDisabled()

    await user.type(screen.getByLabelText("Name"), " ")
    expect(save()).toBeDisabled()
    await user.click(screen.getByRole("button", { name: "Suspended" }))
    await user.clear(screen.getByLabelText("Allowed email domain"))
    await user.type(screen.getByLabelText("Allowed email domain"), "@Northwind.COM")
    await user.click(save())

    expect(onSubmit).toHaveBeenCalledWith({
      organization: { allowed_email_domain: "northwind.com", status: "suspended" },
      entry: null,
    })
  })

  it("asks for confirmation only when a set entry value changes", async () => {
    const { onSubmit, user, save } = await renderDialog()

    await user.click(screen.getByRole("combobox", { name: "Open entry run" }))
    await user.click(await screen.findByRole("option", { name: "Tryout" }))
    await user.type(screen.getByLabelText("Completion code"), " NWH-2026 ")
    expect(screen.queryByRole("checkbox", { name: CONFIRM })).toBeNull()
    expect(save()).toBeEnabled()

    await user.clear(screen.getByLabelText("Completion redirect URL"))
    expect(save()).toBeDisabled()
    await user.click(screen.getByRole("checkbox", { name: CONFIRM }))
    await user.click(save())

    expect(onSubmit).toHaveBeenCalledWith({
      organization: null,
      entry: {
        study_entry_run_id: "run-1",
        open_entry_run_id: "run-2",
        study_completion_redirect_url: null,
        study_completion_code: "NWH-2026",
      },
    })
  })

  it("refuses an empty name and a redirect that is not an http URL", async () => {
    const { onSubmit, user, save } = await renderDialog()

    await user.clear(screen.getByLabelText("Name"))
    await user.clear(screen.getByLabelText("Completion redirect URL"))
    await user.type(screen.getByLabelText("Completion redirect URL"), "javascript:alert(1)")
    await user.click(screen.getByRole("checkbox", { name: CONFIRM }))
    await user.click(save())

    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByText("Enter a name.")).toBeInTheDocument()
    expect(screen.getByText("Enter a URL such as https://example.com/end.")).toBeInTheDocument()
  })

  it("shows the entry load state and still saves organization fields when the entry cannot load", async () => {
    const { unmount } = render(
      <EditOrganizationDialog open onOpenChange={vi.fn()} initial={INITIAL} entry={{ state: "loading" }} onSubmit={vi.fn()} />,
    )
    expect(screen.getByLabelText("Loading entry settings")).toBeInTheDocument()
    expect(screen.queryByLabelText("Completion code")).toBeNull()
    unmount()

    const { onSubmit, user, save } = await renderDialog({ state: "error", message: "Entry settings are unavailable." })
    expect(screen.getByRole("alert")).toHaveTextContent("Entry settings are unavailable.")
    expect(screen.queryByLabelText("Completion code")).toBeNull()
    await user.click(screen.getByRole("button", { name: "Archived" }))
    await user.click(save())
    expect(onSubmit).toHaveBeenCalledWith({ organization: { status: "archived" }, entry: null })
  })

  it("shows the running state on Save while the save runs", () => {
    render(<EditOrganizationDialog open onOpenChange={vi.fn()} initial={INITIAL} entry={READY} pending onSubmit={vi.fn()} />)
    const save = screen.getByRole("button", { name: "Save" })
    expect(save).toBeDisabled()
    expect(save).toHaveAttribute("aria-busy", "true")
  })
})
