// Next keeps a left route mounted under a hidden Activity. A popup left open on
// that route must not come back, with its scrim and scroll lock, on Back and
// Forward.
import { Activity, useState, type ReactNode } from "react"
import { render, screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { expect, it } from "vitest"

import { PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { AlertDialog, AlertDialogContent, AlertDialogTitle } from "@/components/ui/alert-dialog"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"

function DialogPage() {
  const [open, setOpen] = useState(false)
  return <>
    <button onClick={() => setOpen(true)}>Open</button>
    <PortalDialog open={open} onOpenChange={setOpen}>
      <PortalDialogForm title="Organization" footer={null} onSubmit={() => {}} />
    </PortalDialog>
  </>
}

function AlertDialogPage() {
  const [open, setOpen] = useState(false)
  return <>
    <button onClick={() => setOpen(true)}>Open</button>
    <AlertDialog open={open} onOpenChange={setOpen}>
      <AlertDialogContent><AlertDialogTitle>Submit?</AlertDialogTitle></AlertDialogContent>
    </AlertDialog>
  </>
}

function SelectPage() {
  return (
    <Select defaultValue="a" items={[{ value: "a", label: "Alpha" }]}>
      <SelectTrigger aria-label="Open"><SelectValue /></SelectTrigger>
      <SelectContent><SelectItem value="a">Alpha</SelectItem></SelectContent>
    </Select>
  )
}

// Opens the popup, leaves the route, and comes back to it.
async function leaveAndRestore(page: ReactNode, opener: "button" | "combobox", popup: "dialog" | "alertdialog" | "listbox") {
  const original = location.href
  const route = (visible: boolean) => <Activity mode={visible ? "visible" : "hidden"}>{page}</Activity>
  try {
    const view = render(route(true))
    await userEvent.click(screen.getByRole(opener, { name: "Open" }))
    expect(await screen.findByRole(popup)).toBeVisible()
    history.replaceState(null, "", "/another-route")
    view.rerender(route(false))
    history.replaceState(null, "", original)
    view.rerender(route(true))
    await waitFor(() => expect(screen.queryByRole(popup)).toBeNull())
  } finally {
    history.replaceState(null, "", original)
  }
}

it("keeps a dismissed dialog and its scrim off a restored route", async () => {
  await leaveAndRestore(<DialogPage />, "button", "dialog")
  expect(document.querySelector('[data-slot="dialog-overlay"]')).toBeNull()
})

it("keeps a dismissed alert dialog off a restored route", async () => {
  await leaveAndRestore(<AlertDialogPage />, "button", "alertdialog")
  expect(document.querySelector('[data-slot="alert-dialog-overlay"]')).toBeNull()
})

it("keeps a dismissed select list off a restored route", async () => {
  await leaveAndRestore(<SelectPage />, "combobox", "listbox")
})
