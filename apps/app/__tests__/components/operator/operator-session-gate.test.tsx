import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen } from "@testing-library/react"
import { beforeEach, describe, expect, it, vi } from "vitest"

const { readStoredOperatorSession } = vi.hoisted(() => ({ readStoredOperatorSession: vi.fn() }))
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  readStoredOperatorSession,
}))

import { OperatorSessionGate } from "@/components/operator/operator-session-gate"

function renderGate(calls: string[]) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <OperatorSessionGate preloadScreen={() => calls.push("preload")}>
        {() => {
          calls.push("screen")
          return <p>Screen</p>
        }}
      </OperatorSessionGate>
    </QueryClientProvider>,
  )
}

describe("OperatorSessionGate screen preload", () => {
  beforeEach(() => {
    readStoredOperatorSession.mockReset()
  })

  it("starts the screen download when it reads an active stored session", async () => {
    readStoredOperatorSession.mockReturnValue({
      status: "active",
      token: "op-jwt",
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
    })
    const calls: string[] = []
    renderGate(calls)

    expect(await screen.findByText("Screen")).toBeInTheDocument()
    expect(calls.indexOf("preload")).toBe(0)
    expect(calls.filter((call) => call === "preload")).toHaveLength(1)
  })

  it("waits for sign-in intent when no session is stored", async () => {
    readStoredOperatorSession.mockReturnValue({ status: "signed_out" })
    const calls: string[] = []
    renderGate(calls)

    fireEvent.focus(await screen.findByLabelText("Email"))
    expect(calls).toEqual(["preload"])
  })
})
