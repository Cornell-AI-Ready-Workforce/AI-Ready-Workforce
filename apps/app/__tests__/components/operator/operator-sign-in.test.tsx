import { describe, it, expect, vi, beforeEach } from "vitest"
import { screen, waitFor } from "@testing-library/react"
import userEvent from "@testing-library/user-event"

import { renderWithQuery as render } from "@/__tests__/render-with-query"
import { OperatorSignIn } from "@/components/operator/operator-sign-in"

const { mintOperatorToken } = vi.hoisted(() => ({ mintOperatorToken: vi.fn() }))

vi.mock("@/lib/aiw/operator-client", async (importActual) => {
  const actual = await importActual<typeof import("@/lib/aiw/operator-client")>()
  return { ...actual, mintOperatorToken }
})

// Imported AFTER the mock so the real class is used for instanceof checks.
import { OperatorApiError } from "@/lib/aiw/operator-client"

describe("OperatorSignIn", () => {
  beforeEach(() => {
    mintOperatorToken.mockReset()
  })

  async function fillAndSubmit() {
    const user = userEvent.setup()
    await user.type(screen.getByLabelText("Email"), "operator@cornell.edu")
    await user.type(screen.getByLabelText("Password"), "shared-secret")
    await user.click(screen.getByRole("button", { name: /sign in/i }))
    return user
  }

  it("shows the explicit failure detail and does not sign in when the mint is rejected", async () => {
    mintOperatorToken.mockRejectedValue(
      new OperatorApiError("Invalid email or password.", 401, "unauthorized"),
    )
    const onSignedIn = vi.fn()
    render(<OperatorSignIn onSignedIn={onSignedIn} />)

    await fillAndSubmit()

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.")
    expect(onSignedIn).not.toHaveBeenCalled()
  })

  it("hands the complete minted session to onSignedIn on success", async () => {
    const minted = {
      access_token: "op-jwt",
      token_type: "bearer",
      expires_at: "2026-08-10T00:00:00Z",
      kid: "k1",
    }
    mintOperatorToken.mockResolvedValue(minted)
    const onSignedIn = vi.fn()
    render(<OperatorSignIn onSignedIn={onSignedIn} />)

    await fillAndSubmit()

    await waitFor(() => expect(onSignedIn).toHaveBeenCalledWith(minted))
    expect(mintOperatorToken).toHaveBeenCalledWith({
      email: "operator@cornell.edu",
      password: "shared-secret",
    })
  })

  it("announces the persistent sign-in status while the request is pending", async () => {
    mintOperatorToken.mockReturnValue(new Promise(() => undefined))
    render(<OperatorSignIn onSignedIn={vi.fn()} />)

    await fillAndSubmit()

    const status = screen.getByRole("status")
    expect(status).toHaveTextContent("Signing in…")
    expect(status).toHaveAttribute("aria-live", "polite")
    expect(status).toHaveAttribute("aria-atomic", "true")
  })

  // The console's code starts downloading before the operator signs in.
  it("reports intent when focus enters the form", async () => {
    const onIntent = vi.fn()
    render(<OperatorSignIn onSignedIn={vi.fn()} onIntent={onIntent} />)

    await userEvent.setup().click(screen.getByLabelText("Email"))

    expect(onIntent).toHaveBeenCalled()
  })
})
