import { act, fireEvent, screen, within } from "@testing-library/react"

// Ends the Task 1 tour the one way it ends (L749): the step's own control on
// each step, up to Done. A step that waits on the candidate to open or type in
// a file has no enabled control, so a test that reaches one walks it itself.
export async function finishTour() {
  for (let step = 0; step < 10; step += 1) {
    const popup = screen.queryByRole("dialog", { name: "Workspace tour" })
    if (!popup) return
    const control = await within(popup).findByRole("button", { name: /^(Next|Done)$/ })
    if (control.hasAttribute("disabled")) throw new Error("the tour waits on the candidate at this step")
    await act(async () => {
      fireEvent.click(control)
    })
  }
  throw new Error("the tour did not end in ten steps")
}
