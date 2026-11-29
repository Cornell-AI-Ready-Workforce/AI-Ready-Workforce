import { fireEvent, screen, within } from "@testing-library/react"

// An editor's Cancel asks first (L635): press Cancel, then Discard in the dialog.
export function discardDraft(scope?: HTMLElement) {
  fireEvent.click((scope ? within(scope) : screen).getByRole("button", { name: "Cancel" }))
  fireEvent.click(screen.getByRole("button", { name: "Discard" }))
}
