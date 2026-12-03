// A locked portal dialog (a running job) cannot close, so each of its close
// controls says so: Cancel is disabled with the close button.
import { render, screen, within } from "@testing-library/react"
import type { ReactElement } from "react"
import { describe, expect, it, vi } from "vitest"

import { AddScenarioDialog } from "@/components/operator/add-scenario-dialog"
import { CreateOrganizationDialog } from "@/components/operator/create-organization-dialog"
import { EditOrganizationDialog } from "@/components/operator/edit-organization-dialog"

const LOCKED: [string, ReactElement][] = [
  ["Create organization", <CreateOrganizationDialog key="create" open onOpenChange={vi.fn()} baseHost="example.org" pending onSubmit={vi.fn()} />],
  ["Add scenario", <AddScenarioDialog key="add" open onOpenChange={vi.fn()} scenarios={[]} pending onSubmit={vi.fn()} />],
  [
    "Edit organization",
    <EditOrganizationDialog
      key="edit"
      open
      onOpenChange={vi.fn()}
      initial={{ name: "Northwind Health", emailDomain: "northwind.org", status: "active" }}
      entry={{ state: "loading" }}
      pending
      onSubmit={vi.fn()}
    />,
  ],
]

describe("a locked portal dialog", () => {
  it.each(LOCKED)("disables Cancel with the close button in %s", (_name, dialog) => {
    render(dialog)
    const open = screen.getByRole("dialog")
    expect(within(open).getByRole("button", { name: "Close" })).toBeDisabled()
    expect(within(open).getByRole("button", { name: "Cancel" })).toBeDisabled()
  })
})
