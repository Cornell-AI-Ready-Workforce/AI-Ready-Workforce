import { render, screen } from "@testing-library/react"
import type { ReactElement } from "react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { mockReadTryoutLaunch } = vi.hoisted(() => ({ mockReadTryoutLaunch: vi.fn() }))

vi.mock("@/lib/aiw/tryout-launch", () => ({ readTryoutLaunch: mockReadTryoutLaunch }))

import TryoutPage from "@/app/tryout/page"

async function renderTryout() {
  const launch = TryoutPage().props.children as ReactElement<Record<string, never>, () => Promise<ReactElement>>
  return render(await launch.type())
}

function paragraphs(container: HTMLElement) {
  return Array.from(container.querySelectorAll("p"), (p) => p.textContent?.trim())
}

function postedFields(submit: HTMLElement) {
  return Array.from(new FormData(submit.closest("form")!).entries())
}

describe("tryout page", () => {
  beforeEach(() => {
    mockReadTryoutLaunch.mockReset()
  })

  it("renders the begin form posting to /tryout/start with the run's time limit and second task", async () => {
    mockReadTryoutLaunch.mockResolvedValue({
      mode: "begin", timeLimitMinutes: 30, secondTask: true, offer: "offer-begin-1",
    })
    const { container } = await renderTryout()

    expect(container.querySelector('[data-register="candidate"]')).not.toBeNull()
    expect(screen.getByRole("heading", {
      level: 1, name: "Cornell AI-Ready Workforce Initiative Simulation Center",
    })).toBeInTheDocument()
    expect(screen.getAllByRole("heading")).toHaveLength(1)
    const submit = screen.getByRole("button", { name: "Begin the task" })
    expect(submit).toHaveAttribute("type", "submit")
    expect(submit.closest("form")).toHaveAttribute("method", "post")
    expect(submit.closest("form")).toHaveAttribute("action", "/tryout/start")
    expect(postedFields(submit)).toEqual([["offer", "offer-begin-1"]])
    expect(container.querySelector('input[name="offer"]')).toHaveAttribute("type", "hidden")
    expect(container.querySelector("img")).toHaveAttribute("aria-hidden", "true")
    expect(paragraphs(container)[3]).toBe(
      "You have up to 30 minutes to work on the task. The clock starts once you begin. Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity. Then, you receive another similar task to complete to give you an opportunity to improve.",
    )
    expect(paragraphs(container)).toHaveLength(9)
  })

  it("states no time limit and no second task when the helper reports neither", async () => {
    mockReadTryoutLaunch.mockResolvedValue({
      mode: "begin", timeLimitMinutes: null, secondTask: false, offer: "offer-begin-2",
    })
    const { container } = await renderTryout()

    expect(paragraphs(container)[3]).toBe(
      "Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.",
    )
    const submit = screen.getByRole("button", { name: "Begin the task" })
    expect(submit.closest("form")).toHaveAttribute("action", "/tryout/start")
    expect(postedFields(submit)).toEqual([["offer", "offer-begin-2"]])
  })

  it("renders the continue form posting to /tryout/start for a resume", async () => {
    mockReadTryoutLaunch.mockResolvedValue({ mode: "continue", offer: "offer-continue-1" })
    const { container } = await renderTryout()

    expect(container.querySelector('[data-register="candidate"]')).not.toBeNull()
    expect(screen.getByRole("heading", { level: 1, name: "Welcome back" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Begin the task" })).not.toBeInTheDocument()
    const submit = screen.getByRole("button", { name: "Continue your assessment" })
    expect(submit.closest("form")).toHaveAttribute("method", "post")
    expect(submit.closest("form")).toHaveAttribute("action", "/tryout/start")
    expect(postedFields(submit)).toEqual([["offer", "offer-continue-1"]])
    expect(container.querySelector('input[name="offer"]')).toHaveAttribute("type", "hidden")
  })

  it("lets the helper's redirect propagate", async () => {
    mockReadTryoutLaunch.mockRejectedValue(new Error("NEXT_REDIRECT:/tryout/unavailable?reason=unavailable"))

    await expect(renderTryout()).rejects.toThrow("NEXT_REDIRECT:/tryout/unavailable?reason=unavailable")
  })
})
