/**
 * The workbook sheet switch timing (lib/aiw/performance): a click on a sheet
 * tab to the first paint of that sheet's content.
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"

import { ArtifactPreview } from "@/components/candidate/cowork/artifact-preview"
import { installPerformanceReporting } from "@/lib/aiw/performance"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

const WORKBOOK = ["## Sheet: Budget", "| Line | Amount |", "| --- | --- |", "| Ads | 1200 |", "", "## Sheet: Notes", "Freeform note."].join("\n")

const workbook = {
  artifact_id: "artifact-workbook",
  title: "budget.xlsx",
  status: "source",
  format: "workbook",
  latest_revision: { revision_id: "revision-1", revision_number: 1, content: WORKBOOK, metadata: {} },
} as unknown as CandidateWorkspaceArtifact

function afterNextPaint() {
  return new Promise<void>((resolve) => requestAnimationFrame(() => setTimeout(resolve, 0)))
}

function sentOutcomes(): string[] {
  window.dispatchEvent(new Event("pagehide"))
  return vi
    .mocked(fetch)
    .mock.calls.flatMap(([, init]) => (JSON.parse(String(init?.body)) as { measurements: Array<{ operation: string; outcome: string }> }).measurements)
    .filter((measurement) => measurement.operation === "workspace.sheet")
    .map((measurement) => measurement.outcome)
}

beforeAll(() => {
  vi.stubEnv("NEXT_PUBLIC_AIW_TELEMETRY_ENABLED", "true")
  installPerformanceReporting()
})

afterAll(() => {
  vi.unstubAllEnvs()
})

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 202 })))
})

afterEach(() => {
  cleanup()
  window.dispatchEvent(new Event("pagehide"))
  vi.unstubAllGlobals()
})

describe("Workbook sheet switch timing", () => {
  it("ends once the chosen sheet's content is on screen, and cancels a switch a newer one replaces first", async () => {
    render(<ArtifactPreview artifact={workbook} content={WORKBOOK} />)

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    expect(await screen.findByText("Freeform note.")).toBeInTheDocument()
    await afterNextPaint()
    fireEvent.click(screen.getByRole("tab", { name: "Budget" }))
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    await afterNextPaint()

    expect(sentOutcomes()).toEqual(["ok", "cancelled", "ok"])
  })

  it("cancels a switch whose workbook leaves the screen before it shows", async () => {
    const { unmount } = render(<ArtifactPreview artifact={workbook} content={WORKBOOK} />)

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }))
    unmount()
    await afterNextPaint()

    expect(sentOutcomes()).toEqual(["cancelled"])
  })
})
