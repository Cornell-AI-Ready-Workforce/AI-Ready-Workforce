// While Submit's link-and-submit runs, the linking dialog cannot close, so
// each of its close controls says so: the close button is disabled with Cancel.
import { afterEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"

import { SubmitDeliverables } from "@/components/candidate/cowork/submit-deliverables"
import type { CoworkArtifact, CoworkDeliverable } from "@/lib/aiw/cowork-workspace"

afterEach(cleanup)

const SUMMARY: CoworkDeliverable = {
  key: "summary",
  label: "Summary",
  selectedArtifactId: null,
  selectedArtifactTitle: null,
  eligibleArtifactIds: ["artifact-summary"],
  linkedElsewhere: [],
}

const OUTPUT: CoworkArtifact = {
  artifactId: "artifact-summary",
  name: "summary.md",
  ext: "md",
  updatedAt: "1:00 PM",
  href: "#workspace-artifact-artifact-summary",
  status: "active",
}

describe("Submit's linking dialog", () => {
  it("disables its close button with Cancel while the link runs", async () => {
    render(
      <SubmitDeliverables
        onSubmit={vi.fn()}
        onLink={vi.fn(() => new Promise<never>(() => {}))}
        deliverables={[SUMMARY]}
        outputs={[OUTPUT]}
        validationKey="v1"
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Submit" }))
    const dialog = await screen.findByRole("dialog", { name: "Select the artifact to submit as your Summary" })
    fireEvent.click(within(dialog).getByRole("radio", { name: "summary.md" }))
    fireEvent.click(within(dialog).getByRole("button", { name: "Submit" }))

    expect(within(dialog).getByRole("button", { name: /Submitting…/ })).toHaveAttribute("aria-busy", "true")
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled()
    expect(within(dialog).getByRole("button", { name: "Close" })).toBeDisabled()
  })
})
