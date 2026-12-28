import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { EmployeesSection, OrgDetailHeader } from "@/components/operator/ops-organization-detail"

describe("OrgDetailHeader", () => {
  const props = {
    name: "Northwind Health", organizationsHref: "/operator", host: "northwind.example", emailDomain: "northwind.org",
    created: "Sep 12, 2026", researchHref: "#research", onEnter: vi.fn(),
  }

  it("shows the organization status and opens the edit dialog", () => {
    const onEdit = vi.fn()
    render(<OrgDetailHeader {...props} status="suspended" onEdit={onEdit} />)
    expect(screen.getByText("Suspended")).toBeInTheDocument()
    screen.getByRole("button", { name: "Edit organization" }).click()
    expect(onEdit).toHaveBeenCalledOnce()
  })

  it("offers no edit when the read returned no status", () => {
    render(<OrgDetailHeader {...props} status={null} />)
    expect(screen.queryByRole("button", { name: "Edit organization" })).toBeNull()
  })
})

describe("EmployeesSection file drop", () => {
  const CSV = new File(["work_email\na@northwind.org\n"], "spring.csv", { type: "text/csv" })
  const files = { types: ["Files"], files: [CSV] }

  function renderSection() {
    const onFileDrop = vi.fn()
    const onUpload = vi.fn()
    render(
      <EmployeesSection
        emailDomain="northwind.org"
        batches={[{ id: "b1", fileName: "fall.csv", scenario: null, uploaded: "Sep 30, 2026", uploadedBy: "ops@example.org", links: 12, skipped: 0 }]}
        onUpload={onUpload}
        onFileDrop={onFileDrop}
        onDownloadLinks={vi.fn()}
      />,
    )
    return { onFileDrop, onUpload }
  }

  it("takes a file dropped anywhere in the section, such as on a table row", () => {
    const { onFileDrop } = renderSection()
    const row = screen.getByText("fall.csv")

    // A canceled dragover tells the browser that the drop is allowed.
    expect(fireEvent.dragOver(row, { dataTransfer: files })).toBe(false)
    expect(fireEvent.drop(row, { dataTransfer: files })).toBe(false)

    expect(onFileDrop).toHaveBeenCalledExactlyOnceWith(CSV)
  })

  it.each([
    ["two files", [CSV, new File(["b@northwind.org"], "fall.csv", { type: "text/csv" })]],
    ["a file that is not a CSV", [new File(["Write to a@northwind.org"], "notes.txt", { type: "text/plain" })]],
  ])("refuses a drop of %s and says what to drop until the next drag", (_kind, dropped) => {
    const { onFileDrop } = renderSection()
    const row = screen.getByText("fall.csv")

    fireEvent.drop(row, { dataTransfer: { types: ["Files"], files: dropped } })
    expect(onFileDrop).not.toHaveBeenCalled()
    expect(screen.getByRole("alert")).toHaveTextContent("Drop one CSV file.")

    fireEvent.dragOver(row, { dataTransfer: files })
    expect(screen.queryByRole("alert")).toBeNull()
  })

  it("takes a CSV that the system gives no CSV type", () => {
    const { onFileDrop } = renderSection()
    const file = new File(["a@northwind.org"], "Spring.CSV", { type: "application/vnd.ms-excel" })
    fireEvent.drop(screen.getByText("fall.csv"), { dataTransfer: { types: ["Files"], files: [file] } })
    expect(onFileDrop).toHaveBeenCalledExactlyOnceWith(file)
  })

  it("ignores a drag that carries no file", () => {
    const { onFileDrop } = renderSection()
    const row = screen.getByText("fall.csv")
    const link = { types: ["text/uri-list"], files: [] }

    expect(fireEvent.dragOver(row, { dataTransfer: link })).toBe(true)
    expect(fireEvent.drop(row, { dataTransfer: link })).toBe(true)

    expect(onFileDrop).not.toHaveBeenCalled()
  })

  it("opens the upload dialog from the button", () => {
    const { onUpload } = renderSection()

    fireEvent.click(screen.getByRole("button", { name: "Upload CSV" }))

    expect(onUpload).toHaveBeenCalledOnce()
  })
})
