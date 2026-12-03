/**
 * The gate's loading state covers each operator screen's download, so the
 * screen renders with no Suspense fallback. A fallback that commits stays up
 * for React's 300 ms reveal throttle after the code arrives. Each case uses a
 * different screen module, because a loaded module stays loaded.
 */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen } from "@testing-library/react"
import type { ReactElement } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const { readStoredOperatorSession, mintOperatorToken, usageChunk, scenariosChunk } = vi.hoisted(() => {
  function slowChunk() {
    let release = () => {}
    const arrived = new Promise<void>((resolve) => {
      release = resolve
    })
    return { arrived, release: () => release() }
  }
  return {
    readStoredOperatorSession: vi.fn(),
    mintOperatorToken: vi.fn(),
    usageChunk: slowChunk(),
    scenariosChunk: slowChunk(),
  }
})
vi.mock("@/lib/aiw/operator-client", async (importActual) => ({
  ...(await importActual<typeof import("@/lib/aiw/operator-client")>()),
  readStoredOperatorSession,
  mintOperatorToken,
}))
vi.mock("@/components/operator/ops-usage-screen", async () => {
  await usageChunk.arrived
  return { UsageContent: () => <p>Usage screen</p> }
})
vi.mock("@/components/operator/ops-org-scenario-screens", async () => {
  await scenariosChunk.arrived
  return { ScenariosContent: () => <p>Scenarios screen</p> }
})

import { OpsScenariosScreen, OpsUsageScreen } from "@/components/operator/ops-portal"

const LOADING = '[aria-label="Loading operator console"]'

// Collects each loading spinner that enters the page. The gate's own loading
// state is one spinner; a Suspense fallback adds a second.
const loadingEntries = new Set<Element>()
const observer = new MutationObserver((records) => {
  for (const record of records) {
    for (const node of record.addedNodes) {
      if (!(node instanceof Element)) continue
      if (node.matches(LOADING)) loadingEntries.add(node)
      node.querySelectorAll(LOADING).forEach((spinner) => loadingEntries.add(spinner))
    }
  }
})

function renderPortal(ui: ReactElement) {
  render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>)
}

describe("operator screen download", () => {
  beforeEach(() => {
    loadingEntries.clear()
    observer.observe(document.body, { subtree: true, childList: true })
  })

  afterEach(() => {
    observer.disconnect()
  })

  it("shows a stored session's screen with no Suspense fallback", async () => {
    readStoredOperatorSession.mockReturnValue({
      status: "active",
      token: "op-jwt",
      expiresAt: new Date(Date.now() + 60_000).toISOString(),
    })
    renderPortal(<OpsUsageScreen />)
    expect(await screen.findByLabelText("Loading operator console")).toBeInTheDocument()

    usageChunk.release()
    expect(await screen.findByText("Usage screen")).toBeInTheDocument()
    expect(loadingEntries.size).toBe(1)
  })

  it("shows the screen after sign-in once its code arrives", async () => {
    readStoredOperatorSession.mockReturnValue({ status: "signed_out" })
    mintOperatorToken.mockResolvedValue({
      access_token: "op-jwt",
      token_type: "bearer",
      expires_at: new Date(Date.now() + 60_000).toISOString(),
      kid: "k1",
    })
    renderPortal(<OpsScenariosScreen />)
    fireEvent.change(await screen.findByLabelText("Email"), { target: { value: "operator@cornell.edu" } })
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "shared-secret" } })
    loadingEntries.clear()
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByLabelText("Loading operator console")).toBeInTheDocument()

    scenariosChunk.release()
    expect(await screen.findByText("Scenarios screen")).toBeInTheDocument()
    expect(loadingEntries.size).toBe(1)
  })
})
