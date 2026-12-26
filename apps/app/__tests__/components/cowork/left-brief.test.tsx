import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, screen, within } from "@testing-library/react"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { LeftBrief } from "@/components/candidate/cowork/left-brief"
import { TopBar } from "@/components/candidate/cowork/top-bar"
import type { CoworkArtifact, CoworkTask } from "@/lib/aiw/cowork-workspace"

afterEach(cleanup)

function taskWithTime(timeRemainingMinutes: number): CoworkTask {
  return {
    id: "task-timer",
    project: "Bowers Research Office",
    title: "Prepare the kickoff note",
    objective: "Draft the requested note.",
    status: "in_progress",
    timeRemainingMinutes,
    deliverables: [],
  }
}

function linkedTask(): CoworkTask {
  return {
    ...taskWithTime(23),
    deliverables: [
      {
        key: "summary",
        label: "Summary",
        selectedArtifactId: "artifact-summary",
        selectedArtifactTitle: "summary.md",
        eligibleArtifactIds: ["artifact-summary"],
        linkedElsewhere: [],
      },
      {
        key: "email",
        label: "Email",
        selectedArtifactId: "artifact-email",
        selectedArtifactTitle: "email.md",
        eligibleArtifactIds: ["artifact-email"],
        linkedElsewhere: [],
      },
    ],
  }
}

function editableArtifact(artifactId: string, name: string): CoworkArtifact {
  return {
    artifactId,
    name,
    ext: "md",
    updatedAt: "1:00 PM",
    href: `#workspace-artifact-${artifactId}`,
    status: "active",
  }
}

describe("Workspace header attempt timer", () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it.each([
    {
      minutes: 23,
      border: "border-transparent",
      background: "bg-[var(--color-surface-card)]",
      foreground: "text-[var(--color-heading)]",
    },
    {
      minutes: 8,
      border: "border-[var(--color-warn-bd)]",
      background: "bg-[var(--color-warn-bg)]",
      foreground: "text-[var(--color-warn-fg)]",
    },
    {
      minutes: 3,
      border: "border-[var(--color-ruby-bd)]",
      background: "bg-[var(--color-ruby-bg)]",
      foreground: "text-[var(--color-ruby)]",
    },
  ])("renders the $minutes minute timer state", ({ minutes, border, background, foreground }) => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-08-31T12:00:00Z"))
    render(
      <TopBar
        project="Bowers Research Office"
        timeRemainingMinutes={minutes}
        workspaceMutable
        panelOpen
        onTogglePanel={() => {}}
      />,
    )

    const announce = screen.getByText(`${minutes} minutes remaining`)
    expect(announce).toHaveAttribute("aria-live", "polite")
    expect(announce).toHaveClass("sr-only")
    const timer = announce.parentElement as HTMLElement
    expect(timer).toHaveClass(border, background)
    const ticking = within(timer).getByText(`${String(minutes).padStart(2, "0")}:00`)
    expect(ticking).toHaveClass(foreground, "tabular-nums")
    // The per-second MM:SS stays out of the accessibility tree; only the
    // per-minute polite region announces.
    expect(ticking).toHaveAttribute("aria-hidden", "true")
  })

  it("ticks once per second from the durable deadline", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-08-31T12:00:00Z"))
    render(
      <TopBar
        project="Bowers Research Office"
        timeRemainingMinutes={25}
        timeboxDeadlineAt="2026-08-31T12:24:31Z"
        workspaceMutable
        panelOpen
        onTogglePanel={() => {}}
      />,
    )

    expect(screen.getByText("24:31")).toBeInTheDocument()
    act(() => vi.advanceTimersByTime(1_000))
    expect(screen.getByText("24:30")).toBeInTheDocument()

    vi.setSystemTime(new Date("2026-08-31T12:00:30Z"))
    act(() => vi.advanceTimersByTime(1_000))
    expect(screen.getByText("24:00")).toBeInTheDocument()
  })

  it("does not duplicate the timer in the task pane", () => {
    render(<LeftBrief task={taskWithTime(23)} outputs={[]} />)

    expect(screen.queryByText(/remaining/)).toBeNull()
  })
})

describe("LeftBrief deliverable selection visibility", () => {
  const linkedOutputs = [
    editableArtifact("artifact-summary", "summary.md"),
    editableArtifact("artifact-email", "email.md"),
  ]

  it("opens the link dialog from a linked slot when no other file could replace it", async () => {
    render(
      <LeftBrief
        task={linkedTask()}
        outputs={[
          ...linkedOutputs,
          {
            ...editableArtifact("artifact-evidence", "evidence.png"),
            status: "generated_evidence",
          },
        ]}
        onDeliverableSelectionChange={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Summary" }))

    expect(
      await screen.findByRole("dialog", { name: "Select the artifact to submit as your Summary" }),
    ).toBeInTheDocument()
  })

  it("shows each linking-dialog row with its type icon and no text badge, under a title clear of the close button", async () => {
    render(
      <LeftBrief
        task={linkedTask()}
        outputs={[{ ...editableArtifact("artifact-summary", "summary"), ext: "docu" }, linkedOutputs[1]]}
        onDeliverableSelectionChange={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Summary" }))
    const dialog = await screen.findByRole("dialog", { name: "Select the artifact to submit as your Summary" })

    // The close button sits at the top right; the title keeps clear of it.
    expect(within(dialog).getByRole("heading", { name: "Select the artifact to submit as your Summary" })).toHaveClass("pr-8")
    const row = within(dialog).getByRole("radio", { name: "summary" }).closest("label")!
    expect(row).not.toHaveTextContent(/docu/i)
    expect(row.querySelector('[aria-hidden="true"] svg[aria-label="Document"]')).not.toBeNull()
  })

  it("shows selection controls when a deliverable has no linked artifact", () => {
    const task = linkedTask()
    task.deliverables[1] = {
      ...task.deliverables[1],
      selectedArtifactId: null,
      selectedArtifactTitle: null,
    }
    render(
      <LeftBrief
        task={task}
        outputs={linkedOutputs}
        onDeliverableSelectionChange={vi.fn()}
      />,
    )

    expect(screen.getByRole("button", { name: "Change the artifact for Summary" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Link an artifact to Email" })).toBeInTheDocument()
  })
})

describe("LeftBrief task text", () => {
  it("labels the task text Task (L742)", () => {
    render(<LeftBrief task={taskWithTime(23)} outputs={[]} />)

    const text = screen.getByText("Draft the requested note.")
    expect(text.previousElementSibling).toHaveTextContent(/^Task$/)
    expect(screen.queryByText("Objective")).toBeNull()
  })
})

describe("LeftBrief deliverable slots (L743)", () => {
  function slot(key: string, label: string, title: string | null): CoworkTask["deliverables"][number] {
    return {
      key,
      label,
      selectedArtifactId: title ? `artifact-${key}` : null,
      selectedArtifactTitle: title,
      eligibleArtifactIds: [`artifact-${key}`],
      linkedElsewhere: [],
    }
  }

  it("shows one line for a file named as its slot, the label over the file otherwise, and the label alone when unlinked", () => {
    const task = {
      ...taskWithTime(23),
      deliverables: [
        slot("plan", "Kickoff plan", "outputs/Kickoff plan"),
        slot("note", "Kickoff note", "Kickoff note v2"),
        slot("memo", "Budget memo", null),
      ],
    }
    render(
      <LeftBrief
        task={task}
        outputs={[editableArtifact("artifact-plan", "Kickoff plan"), editableArtifact("artifact-note", "Kickoff note v2"), editableArtifact("artifact-memo", "Budget memo")]}
        onDeliverableSelectionChange={vi.fn()}
      />,
    )

    const same = screen.getByRole("button", { name: "Change the artifact for Kickoff plan" })
    expect(same).toHaveTextContent(/^Kickoff plan$/)
    expect(Array.from(same.children, (part) => part.textContent).filter(Boolean)).toEqual(["Kickoff plan"])
    expect(same.querySelector("svg")).not.toBeNull()

    const renamed = screen.getByRole("button", { name: "Change the artifact for Kickoff note" })
    expect(Array.from(renamed.children, (part) => part.textContent).filter(Boolean)).toEqual(["Kickoff note", "Kickoff note v2"])
    expect(renamed.querySelector("svg")).not.toBeNull()

    const unlinked = screen.getByRole("button", { name: "Link an artifact to Budget memo" })
    expect(Array.from(unlinked.children, (line) => line.textContent)).toEqual(["Budget memo"])
    expect(unlinked.querySelector("svg")).toBeNull()
  })

  it("opens the link dialog from a one-line slot to change its file", async () => {
    render(
      <LeftBrief
        task={{ ...taskWithTime(23), deliverables: [slot("plan", "Kickoff plan", "Kickoff plan")] }}
        outputs={[editableArtifact("artifact-plan", "Kickoff plan")]}
        onDeliverableSelectionChange={vi.fn()}
      />,
    )

    fireEvent.click(screen.getByRole("button", { name: "Change the artifact for Kickoff plan" }))
    expect(await screen.findByRole("dialog", { name: "Select the artifact to submit as your Kickoff plan" })).toBeInTheDocument()
  })
})

describe("LeftBrief primary source", () => {
  it("opens the curated primary source from the objective", async () => {
    const onArtifactOpen = vi.fn()
    const task = {
      ...taskWithTime(23),
      objective: "Read Dana's email and the supporting files.",
      primarySource: { materialId: "request-email", label: "Dana's email" },
    }
    const artifact = {
      name: "Dana's email",
      ext: "emai",
      updatedAt: "1:00 PM",
      href: "#workspace-artifact-request",
      artifactId: "artifact-request",
      materialId: "request-email",
    }

    render(
      <LeftBrief
        task={task}
        outputs={[]}
        artifacts={[artifact]}
        onArtifactOpen={onArtifactOpen}
      />,
    )

    const link = screen.getByRole("button", { name: "Open Dana's email" })
    expect(link.closest("p")).toHaveTextContent("Read Dana's email and the supporting files.")
    fireEvent.click(link)
    expect(onArtifactOpen).toHaveBeenCalledWith("artifact-request", "Dana's email")
  })
})

describe("LeftBrief tour anchor", () => {
  it("wraps the Deliverables list and the Submit footer in one anchor", () => {
    render(
      <LeftBrief
        task={linkedTask()}
        outputs={[editableArtifact("artifact-summary", "summary.md"), editableArtifact("artifact-email", "email.md")]}
        footer={<button type="button">Submit work</button>}
      />,
    )

    // The tour's last step spotlights both, so both sit inside the one element
    // it measures.
    const anchor = document.getElementById("cowork-tour-deliverables")!
    expect(within(anchor).getByText("Deliverables")).toBeInTheDocument()
    expect(within(anchor).getByRole("button", { name: "Submit work" })).toBeInTheDocument()

    // The height cap belongs to the wrapper: a percentage max-height on the
    // section stops resolving once the section has no definite height above it.
    expect(anchor.className).toContain("max-h-[45%]")
    expect(anchor.querySelector("section")!.className).not.toContain("max-h")
  })
})
