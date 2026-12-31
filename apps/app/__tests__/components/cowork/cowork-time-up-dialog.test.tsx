import type { ReactElement } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"

import { buildCoworkApi, buildCoworkSnapshot } from "@/__tests__/factories/cowork-workspace"
import { CoworkWorkspace } from "@/components/candidate/cowork/cowork-workspace"
import type { CoworkSubmitResult } from "@/components/candidate/cowork/submit-deliverables"
import type { CoworkTaskStatus } from "@/lib/aiw/cowork-workspace"
import type { FeedbackCondition } from "@/lib/aiw/types"

// L615: the time-up dialog follows the progress poll's timebox_state.

vi.mock("@/components/ui/resizable", () => import("@/__tests__/mocks/resizable"))

afterEach(cleanup)

const DIALOG_NAME = "Your saved work was submitted."

type Poll = { timebox_state: "running" | "expired"; time_remaining_minutes: number }

function setup({
  polls,
  status = "in_progress",
  feedbackCondition = "ai_feedback",
  studyExit,
  onSubmit = vi.fn<() => Promise<CoworkSubmitResult>>(),
}: {
  polls: Poll[]
  status?: CoworkTaskStatus
  feedbackCondition?: FeedbackCondition
  studyExit?: boolean
  onSubmit?: () => Promise<CoworkSubmitResult>
}) {
  const base = buildCoworkSnapshot("active")
  const snapshot = { ...base, task: { ...base.task, status } }
  let index = 0
  const getWorkspaceProgress = vi.fn().mockImplementation(async () => {
    const poll = polls[Math.min(index, polls.length - 1)]
    return {
      steps: [],
      timebox_deadline_at: null,
      ...poll,
      deliverables: base.task.deliverables.map((deliverable, slot) => ({
        key: deliverable.key,
        label: deliverable.label,
        selected_artifact_id: `artifact-${slot}`,
        selected_artifact_title: `file-${slot}.md`,
        eligible_artifact_ids: [`artifact-${slot}`],
        linked_elsewhere: [],
      })),
    }
  })
  const queryClient = new QueryClient({ defaultOptions: { queries: { gcTime: Infinity, retry: false } } })
  const ui: ReactElement = (
    <QueryClientProvider client={queryClient}>
      <CoworkWorkspace
        feedbackCondition={feedbackCondition}
        studyExit={studyExit}
        snapshot={snapshot}
        sessionId="session-1"
        api={buildCoworkApi({ getWorkspaceProgress })}
        onSubmit={onSubmit}
      />
    </QueryClientProvider>
  )
  render(ui)
  const nextPoll = async () => {
    index += 1
    await act(() => queryClient.refetchQueries())
  }
  return { getWorkspaceProgress, nextPoll }
}

async function firstPollLanded(getWorkspaceProgress: ReturnType<typeof vi.fn>) {
  await waitFor(() => expect(getWorkspaceProgress).toHaveBeenCalled())
  await screen.findByText("Ranked ad-set table — ROAS, CPA, spend share")
}

describe("Cowork Workspace time-up dialog", () => {
  it("opens with one link when the poll moves from running to expired", async () => {
    const { getWorkspaceProgress, nextPoll } = setup({
      polls: [
        { timebox_state: "running", time_remaining_minutes: 1 },
        { timebox_state: "expired", time_remaining_minutes: 0 },
      ],
    })
    await firstPollLanded(getWorkspaceProgress)
    expect(screen.queryByRole("dialog")).toBeNull()

    await nextPoll()
    const dialog = await screen.findByRole("dialog", { name: DIALOG_NAME })
    expect(dialog).toHaveTextContent(/^Your saved work was submitted\.View your feedback$/)
    expect(within(dialog).queryAllByRole("button")).toHaveLength(0)
    const links = within(dialog).getAllByRole("link")
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAccessibleName("View your feedback")
    expect(links[0]).toHaveAttribute("href", "/session/session-1/feedback")
  })

  it("sends the self-reflection arm to the footer's Continue target", async () => {
    const { getWorkspaceProgress, nextPoll } = setup({
      feedbackCondition: "self_reflection",
      polls: [
        { timebox_state: "running", time_remaining_minutes: 1 },
        { timebox_state: "expired", time_remaining_minutes: 0 },
      ],
    })
    await firstPollLanded(getWorkspaceProgress)

    await nextPoll()
    const dialog = await screen.findByRole("dialog", { name: DIALOG_NAME })
    const link = within(dialog).getByRole("link")
    expect(link).toHaveAccessibleName("Continue")
    expect(link).toHaveAttribute("href", "/session/session-1/reflection")
  })

  it.each<[string, FeedbackCondition, boolean | undefined, string]>([
    ["a study exit in the chat arm", "ai_feedback_chat", true, "Continue"],
    ["a study exit in the control arm", "self_reflection", true, "Continue"],
    ["the chat arm without a study exit", "ai_feedback_chat", undefined, "View your feedback"],
  ])("sends %s to the feedback page", async (_case, feedbackCondition, studyExit, label) => {
    const { getWorkspaceProgress, nextPoll } = setup({
      feedbackCondition,
      studyExit,
      polls: [
        { timebox_state: "running", time_remaining_minutes: 1 },
        { timebox_state: "expired", time_remaining_minutes: 0 },
      ],
    })
    await firstPollLanded(getWorkspaceProgress)

    await nextPoll()
    const dialog = await screen.findByRole("dialog", { name: DIALOG_NAME })
    const link = within(dialog).getByRole("link")
    expect(link).toHaveAccessibleName(label)
    expect(link).toHaveAttribute("href", "/session/session-1/feedback")
  })

  it("does not open after a manual Submit", async () => {
    const onSubmit = vi.fn<() => Promise<CoworkSubmitResult>>().mockResolvedValue({ ok: true })
    const { getWorkspaceProgress, nextPoll } = setup({
      onSubmit,
      polls: [
        { timebox_state: "running", time_remaining_minutes: 1 },
        { timebox_state: "expired", time_remaining_minutes: 0 },
      ],
    })
    await firstPollLanded(getWorkspaceProgress)

    fireEvent.click(screen.getByRole("button", { name: /^submit$/i }))
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))
    await screen.findByText("Submitted")

    await nextPoll()
    await screen.findByText("Submitted — your work can't be changed.")
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("stays shut while a manual Submit is in flight when the expired poll lands", async () => {
    let answer: (result: CoworkSubmitResult) => void = () => {}
    const onSubmit = vi.fn<() => Promise<CoworkSubmitResult>>(
      () => new Promise((resolve) => { answer = resolve }),
    )
    const { getWorkspaceProgress, nextPoll } = setup({ onSubmit, polls: [{ timebox_state: "running", time_remaining_minutes: 1 }, { timebox_state: "expired", time_remaining_minutes: 0 }] })
    await firstPollLanded(getWorkspaceProgress)

    fireEvent.click(screen.getByRole("button", { name: /^submit$/i }))
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1))

    await nextPoll()
    await screen.findByText("Submitted — your work can't be changed.")
    expect(screen.queryByRole("dialog", { name: DIALOG_NAME })).toBeNull()
    await act(async () => answer({ ok: true }))
    expect(screen.queryByRole("dialog", { name: DIALOG_NAME })).toBeNull()
  })

  it("opens after a manual Submit that failed", async () => {
    const onSubmit = vi.fn<() => Promise<CoworkSubmitResult>>().mockResolvedValue({ ok: false, error: "Submit failed." })
    const { getWorkspaceProgress, nextPoll } = setup({ onSubmit, polls: [{ timebox_state: "running", time_remaining_minutes: 1 }, { timebox_state: "expired", time_remaining_minutes: 0 }] })
    await firstPollLanded(getWorkspaceProgress)

    fireEvent.click(screen.getByRole("button", { name: /^submit$/i }))
    fireEvent.click(await screen.findByRole("button", { name: "Submit now" }))
    await screen.findByText("Submit failed.")

    await nextPoll()
    expect(await screen.findByRole("dialog", { name: DIALOG_NAME })).toBeInTheDocument()
  })

  it.each<[string, CoworkTaskStatus, Poll[]]>([
    ["was submitted before this visit", "in_review", [{ timebox_state: "running", time_remaining_minutes: 1 }, { timebox_state: "expired", time_remaining_minutes: 0 }]],
    ["ended before this visit", "in_progress", [{ timebox_state: "expired", time_remaining_minutes: 0 }]],
  ])("does not open for a session that %s", async (_case, status, polls) => {
    const { getWorkspaceProgress, nextPoll } = setup({ status, polls })
    await firstPollLanded(getWorkspaceProgress)

    await nextPoll()
    await screen.findByText("Submitted — your work can't be changed.")
    expect(screen.queryByRole("dialog")).toBeNull()
  })
})
