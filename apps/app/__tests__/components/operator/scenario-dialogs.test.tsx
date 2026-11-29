import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { describe, expect, it, vi } from "vitest"

import { AddScenarioDialog } from "@/components/operator/add-scenario-dialog"
import type { PickerScenario } from "@/components/operator/scenario-picker"
import { UploadCsvDialog } from "@/components/operator/upload-csv-dialog"

const DRAFTS_TIP = "Open decision: Open: whether Draft scenarios appear in the picker. Shown: listed, not selectable."

const LIBRARY: PickerScenario[] = [
  { id: "rd3", name: "Recovery Day v3", taskCount: 2, minutes: 60, status: "published", assigned: true },
  { id: "rd", name: "Recovery Day", taskCount: 2, minutes: 60, status: "published", assigned: true },
  { id: "pro-intake", name: "PRO Intake and Kickoff Email", taskCount: 2, minutes: 90, status: "published" },
  { id: "campaign", name: "Segment the campaign and draft the emails", taskCount: 2, minutes: 90, status: "draft" },
]

describe("AddScenarioDialog", () => {
  it("lists drafts and assigned scenarios as disabled and only lets a free published one be added", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<AddScenarioDialog open onOpenChange={vi.fn()} scenarios={LIBRARY} onSubmit={onSubmit} />)

    expect(screen.getByRole("radio", { name: /Recovery Day v3/ })).toHaveAttribute("aria-disabled", "true")
    expect(screen.getByRole("radio", { name: /Segment the campaign/ })).toHaveAttribute("aria-disabled", "true")
    expect(screen.getByRole("radio", { name: /PRO Intake/ })).not.toHaveAttribute("aria-disabled", "true")
    expect(screen.getByRole("button", { name: DRAFTS_TIP })).toBeInTheDocument()

    await user.click(screen.getByRole("radio", { name: /Segment the campaign/ }))
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole("alert")).toHaveTextContent("Select a scenario.")

    await user.click(screen.getByRole("radio", { name: /PRO Intake/ }))
    expect(screen.queryByRole("alert")).toBeNull()
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).toHaveBeenCalledWith("pro-intake", { conditionAssignment: "fixed", feedbackCondition: "ai_feedback" })
  })

  it("sends a fixed arm from the Arm list and no arm for a randomized assignment", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    render(<AddScenarioDialog open onOpenChange={vi.fn()} scenarios={LIBRARY} onSubmit={onSubmit} />)

    await user.click(screen.getByRole("radio", { name: /PRO Intake/ }))
    await user.click(screen.getByRole("combobox", { name: "Arm" }))
    await user.click(await screen.findByRole("option", { name: "Self-reflection" }))
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).toHaveBeenLastCalledWith("pro-intake", { conditionAssignment: "fixed", feedbackCondition: "self_reflection" })

    await user.click(screen.getByRole("button", { name: "Randomized" }))
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).toHaveBeenLastCalledWith("pro-intake", { conditionAssignment: "randomized", feedbackCondition: null })
  })

  // L569, L574, L576: one task runs AI feedback or AI feedback + chat, fixed.
  it("blocks Randomized and Self-reflection with their reason for a one-task scenario", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    const scenarios: PickerScenario[] = [
      { id: "rd3", name: "Recovery Day v3", taskCount: 2, minutes: 60, status: "published" },
      { id: "hr", name: "HR onboarding", taskCount: 1, minutes: 35, status: "published" },
    ]
    render(<AddScenarioDialog open onOpenChange={vi.fn()} scenarios={scenarios} onSubmit={onSubmit} />)
    const arm = () => screen.getByRole("combobox", { name: "Arm" })

    // A two-task scenario keeps the full controls.
    await user.click(screen.getByRole("radio", { name: /Recovery Day v3/ }))
    await user.click(arm())
    await user.click(await screen.findByRole("option", { name: "Self-reflection" }))
    expect(screen.getByRole("button", { name: "Randomized" })).toBeEnabled()
    expect(screen.queryByText(/Needs a two-task/)).toBeNull()

    // Picking a one-task scenario moves Self-reflection to AI feedback.
    await user.click(screen.getByRole("radio", { name: /HR onboarding/ }))
    expect(arm()).toHaveTextContent("AI feedback")
    expect(arm()).not.toHaveTextContent("Self-reflection")
    expect(screen.getByRole("button", { name: "Randomized" })).toBeDisabled()
    expect(screen.getByText("Randomized: Needs a two-task scenario")).toBeInTheDocument()
    await user.click(arm())
    const reflection = await screen.findByRole("option", { name: /Self-reflection/ })
    expect(reflection).toHaveAttribute("aria-disabled", "true")
    expect(reflection).toHaveTextContent("Needs a two-task scenario")
    const chat = screen.getByRole("option", { name: "AI feedback + chat" })
    expect(chat).not.toHaveAttribute("aria-disabled", "true")
    await user.click(chat)
    expect(document.body).not.toHaveTextContent("Needs a two-task family")
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).toHaveBeenLastCalledWith("hr", { conditionAssignment: "fixed", feedbackCondition: "ai_feedback_chat" })
  })

  it("moves a Randomized assignment to Fixed and AI feedback when a one-task scenario is picked", async () => {
    const user = userEvent.setup()
    const onSubmit = vi.fn()
    const scenarios: PickerScenario[] = [
      { id: "rd3", name: "Recovery Day v3", taskCount: 2, minutes: 60, status: "published" },
      { id: "hr", name: "HR onboarding", taskCount: 1, minutes: 35, status: "published" },
    ]
    render(<AddScenarioDialog open onOpenChange={vi.fn()} scenarios={scenarios} onSubmit={onSubmit} />)

    await user.click(screen.getByRole("radio", { name: /Recovery Day v3/ }))
    await user.click(screen.getByRole("button", { name: "Randomized" }))
    expect(screen.queryByRole("combobox", { name: "Arm" })).toBeNull()
    await user.click(screen.getByRole("radio", { name: /HR onboarding/ }))
    expect(screen.getByRole("combobox", { name: "Arm" })).toHaveTextContent("AI feedback")
    await user.click(screen.getByRole("button", { name: "Add scenario" }))
    expect(onSubmit).toHaveBeenLastCalledWith("hr", { conditionAssignment: "fixed", feedbackCondition: "ai_feedback" })
  })
})

describe("UploadCsvDialog", () => {
  const assigned: PickerScenario[] = [
    { id: "rd3", name: "Recovery Day v3", taskCount: 2, minutes: 60, status: "published" },
    { id: "rd", name: "Recovery Day", taskCount: 2, minutes: 60, status: "published" },
  ]

  it("shows the running state instead of the actions and cannot be closed while links are created", async () => {
    const user = userEvent.setup()
    const onOpenChange = vi.fn()
    render(
      <UploadCsvDialog
        open
        onOpenChange={onOpenChange}
        file={{ name: "acme-new-hires-oct.csv", rows: 62, skipped: 2 }}
        scenarios={assigned}
        pending
        onReplaceFile={vi.fn()}
        onSubmit={vi.fn()}
      />,
    )

    expect(screen.getByRole("status")).toHaveTextContent("Creating links…")
    expect(screen.queryByRole("button", { name: "Create links" })).toBeNull()
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull()
    expect(screen.getByRole("button", { name: "Replace" })).toBeDisabled()

    await user.keyboard("{Escape}")
    expect(onOpenChange).not.toHaveBeenCalled()
  })
})
