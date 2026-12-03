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
