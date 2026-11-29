import { describe, expect, it } from "vitest"
import { render, screen, within } from "@testing-library/react"

import { OperatorRecentSessions } from "@/components/operator/operator-recent-sessions"
import type { OperatorOrganizationRecentSession } from "@/lib/aiw/types"

const SCORED = "2026-08-12T10:00:00Z"

function row(id: string, score_status: OperatorOrganizationRecentSession["score_status"]): OperatorOrganizationRecentSession {
  return {
    id,
    status: "scored",
    review_status: "awaiting_review",
    last_scored_at: SCORED,
    created_at: "2026-08-12T00:00:00Z",
    score_status,
  }
}

describe("OperatorRecentSessions", () => {
  it("labels a retired-score session and shows no score time for it (L541)", () => {
    render(
      <OperatorRecentSessions
        sessions={[row("11111111-3ae3-4762-8058-a00b07dcf16d", null), row("22222222-3ae3-4762-8058-a00b07dcf16d", "scoring_protocol_retired")]}
        formatTimestamp={(value) => (value === SCORED ? "scored-time" : "created-time")}
      />,
    )

    const live = screen.getByRole("rowheader", { name: "11111111" }).closest("tr")!
    const retired = screen.getByRole("rowheader", { name: "22222222" }).closest("tr")!
    expect(within(live).getByText("scored-time")).toBeInTheDocument()
    expect(within(live).queryByText("Old score hidden")).not.toBeInTheDocument()
    expect(within(retired).getByText("Old score hidden")).toBeInTheDocument()
    expect(within(retired).queryByText("scored-time")).not.toBeInTheDocument()
  })
})
