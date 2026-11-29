import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { StaffSetup, StaffSignIn } from "@/components/portal/staff-sign-in"

const fetchMock = vi.fn()
const replace = vi.fn()
const originalLocation = window.location

function reply(status: number, body: unknown = {}) {
  fetchMock.mockResolvedValueOnce(new Response(status === 204 ? null : JSON.stringify(body), { status }))
}

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock)
  Object.defineProperty(window, "location", { value: { ...originalLocation, replace }, writable: true })
})

afterEach(() => {
  vi.unstubAllGlobals()
  Object.defineProperty(window, "location", { value: originalLocation, writable: true })
  vi.clearAllMocks()
})

describe("StaffSignIn", () => {
  it("rejects another domain before calling the server", async () => {
    const user = userEvent.setup()
    render(<StaffSignIn orgName="Acme" emailDomain="acme.example" />)

    await user.type(screen.getByLabelText("Work email"), "dana@other.example")
    await user.type(screen.getByLabelText("Password"), "correct horse battery")
    await user.click(screen.getByRole("button", { name: "Sign in" }))

    expect(screen.getByText("Use your @acme.example email.")).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("shows wrong credentials on the password field and lands on the dashboard after success", async () => {
    const user = userEvent.setup()
    render(<StaffSignIn orgName="Acme" emailDomain="acme.example" />)
    await user.type(screen.getByLabelText("Work email"), "dana.whitfield@acme.example")
    await user.type(screen.getByLabelText("Password"), "wrong password")

    reply(401, { code: "unauthorized", detail: "Sign in required" })
    await user.click(screen.getByRole("button", { name: "Sign in" }))
    expect(await screen.findByText("Email or password is incorrect.")).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith("/api/staff-auth/sign-in", expect.objectContaining({ method: "POST" }))

    reply(200, { email: "dana.whitfield@acme.example" })
    await user.click(screen.getByRole("button", { name: "Sign in" }))
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/dashboard"))
  })

  it("announces a rate limit as a form error, not a credential error", async () => {
    const user = userEvent.setup()
    render(<StaffSignIn orgName="Acme" emailDomain="acme.example" />)
    await user.type(screen.getByLabelText("Work email"), "dana.whitfield@acme.example")
    await user.type(screen.getByLabelText("Password"), "whatever")

    reply(429, { code: "rate_limited", detail: "Rate limit exceeded" })
    await user.click(screen.getByRole("button", { name: "Sign in" }))

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many attempts. Wait a few minutes and try again.")
    expect(screen.queryByText("Email or password is incorrect.")).toBeNull()
  })
})

describe("StaffSetup", () => {
  it("switches to the expired card when the link expires before saving", async () => {
    const user = userEvent.setup()
    render(<StaffSetup orgName="Acme" email="priya.raman@acme.example" token="tok" />)
    await user.type(screen.getByLabelText("New password"), "a long enough password")
    await user.type(screen.getByLabelText("Confirm password"), "a long enough password")

    reply(410, { code: "expired", detail: "Setup link is no longer valid" })
    await user.click(screen.getByRole("button", { name: "Save password" }))

    expect(await screen.findByRole("heading", { name: "Setup link expired" })).toBeInTheDocument()
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      token: "tok",
      password: "a long enough password",
      password_confirmation: "a long enough password",
    })
  })

  it("checks length and match before calling the server", async () => {
    const user = userEvent.setup()
    render(<StaffSetup orgName="Acme" email="priya.raman@acme.example" token="tok" />)

    await user.type(screen.getByLabelText("New password"), "short")
    await user.click(screen.getByRole("button", { name: "Save password" }))
    expect(screen.getByText("Use at least 15 characters.")).toBeInTheDocument()

    await user.clear(screen.getByLabelText("New password"))
    await user.type(screen.getByLabelText("New password"), "a long enough password")
    await user.type(screen.getByLabelText("Confirm password"), "a different password!")
    await user.click(screen.getByRole("button", { name: "Save password" }))
    expect(screen.getByText("Passwords do not match.")).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("lands on the dashboard after saving", async () => {
    const user = userEvent.setup()
    render(<StaffSetup orgName="Acme" email="priya.raman@acme.example" token="tok" />)
    await user.type(screen.getByLabelText("New password"), "a long enough password")
    await user.type(screen.getByLabelText("Confirm password"), "a long enough password")

    reply(200, { email: "priya.raman@acme.example" })
    await user.click(screen.getByRole("button", { name: "Save password" }))
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/dashboard"))
  })
})
