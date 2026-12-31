import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { expect, it, vi } from "vitest"

import { SubmitDeliverables } from "@/components/candidate/cowork/submit-deliverables"

it("clears the dismissed attempt's error when Submit opens again", async () => {
  const user = userEvent.setup()
  render(<SubmitDeliverables deliverables={[]} outputs={[]} validationKey="same"
    onLink={vi.fn()} onSubmit={vi.fn().mockResolvedValue({ ok: false, error: "Temporary failure" })} />)
  await user.click(screen.getByRole("button", { name: "Submit" }))
  await user.click(screen.getByRole("button", { name: "Submit now" }))
  expect(await screen.findByRole("alert")).toHaveTextContent("Temporary failure")
  await user.keyboard("{Escape}")
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
  await user.click(screen.getByRole("button", { name: "Submit" }))
  expect(within(screen.getByRole("alertdialog")).queryByRole("alert")).toBeNull()
})

it("names a file once in the confirmation when its basename is the slot's label", async () => {
  const user = userEvent.setup()
  const slot = (key: string, label: string, title: string) => ({
    key, label, selectedArtifactId: key, selectedArtifactTitle: title, eligibleArtifactIds: [key], linkedElsewhere: [],
  })
  render(<SubmitDeliverables
    deliverables={[slot("memo", "memo.docx", "outputs/memo.docx"), slot("reply", "Reply email", "outputs/reply-to-dana.html")]}
    outputs={[]} validationKey="same" onLink={vi.fn()} onSubmit={vi.fn()} />)
  await user.click(screen.getByRole("button", { name: "Submit" }))
  const rows = within(screen.getByRole("alertdialog")).getAllByRole("listitem")
  expect(rows.map((row) => row.textContent)).toEqual(["memo.docx", "Reply email — reply-to-dana.html"])
})
