import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { Activity } from "react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: vi.fn() }) }))

import { OrgPortalTeam } from "@/components/portal/org-portal"

const EMAIL = "robin.ames@acme.example"
const NOT_FOUND = "No first task found for this email."
const STARTED = "This employee already started the task."
const REFUSED = "This task cannot be reset. Contact AI-Ready Workforce."
const DONE = "Task reset. Ask the employee to open the same link."
const UNAVAILABLE = "The service is unavailable. Try again in a minute."

const fetchMock = vi.fn<(path: string, init: RequestInit) => Promise<Response>>()
const allowed = (dryRun: boolean) => Response.json({ dry_run: dryRun, expires_at: "2027-01-12T04:14:00Z" })
const failed = (status: number, code: string) => Response.json({ code, detail: "Rejected", request_id: "r1" }, { status })
const sentBodies = () => fetchMock.mock.calls.map(([, init]) => JSON.parse(String(init.body)))

function renderTeam(canManage = true) {
  render(<OrgPortalTeam members={[]} emailDomain="acme.example" canManage={canManage} selfEmail="pat.lind@acme.example" />)
}

async function submitEmail(user: ReturnType<typeof userEvent.setup>) {
  await user.type(screen.getByLabelText("Employee email"), EMAIL)
  await user.click(screen.getByRole("button", { name: "Reset task" }))
}

beforeEach(() => {
  fetchMock.mockReset()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
})

describe("employee reset on the Team page", () => {
  it.each([
    ["with a reason", "Could not start", { reason: "could_not_start" }],
    ["without a reason", null, {}],
  ])("checks, confirms and writes %s", async (_case, choice, sentReason) => {
    vi.stubEnv("TZ", "America/New_York")
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(allowed(true)).mockResolvedValueOnce(allowed(false))
    renderTeam()

    await submitEmail(user)

    const dialog = await screen.findByRole("dialog", { name: "Reset this task?" })
    expect(dialog).toHaveAccessibleDescription("The same link works again until Jan 11, 2027, 11:14 PM EST.")
    expect(dialog).not.toHaveTextContent(EMAIL)
    expect(sentBodies()).toEqual([{ email: EMAIL, dry_run: true }])
    if (choice) {
      await user.click(within(dialog).getByRole("combobox", { name: "Reason (optional)" }))
      await user.click(await screen.findByRole("option", { name: choice }))
    }
    await user.click(within(dialog).getByRole("button", { name: "Reset task" }))

    expect(await screen.findByText(DONE)).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(sentBodies()[1]).toEqual({ email: EMAIL, dry_run: false, ...sentReason })
    expect(fetchMock.mock.calls.map(([path, init]) => [path, init.method])).toEqual([
      ["/api/org-portal/employee-reset", "POST"],
      ["/api/org-portal/employee-reset", "POST"],
    ])
    expect(screen.getByLabelText("Employee email")).toHaveValue("")
    expect(document.body).not.toHaveTextContent(EMAIL)
  })

  it("writes nothing after Cancel and returns focus to the button", async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(allowed(true))
    renderTeam()

    await submitEmail(user)
    await user.click(await screen.findByRole("button", { name: "Cancel" }))

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(screen.queryByText(DONE)).toBeNull()
    expect(screen.getByLabelText("Employee email")).toHaveValue(EMAIL)
    expect(screen.getByRole("button", { name: "Reset task" })).toHaveFocus()
  })

  it("shows the running state for the check and for the write", async () => {
    const user = userEvent.setup()
    const check = Promise.withResolvers<Response>()
    const write = Promise.withResolvers<Response>()
    fetchMock.mockReturnValueOnce(check.promise).mockReturnValueOnce(write.promise)
    renderTeam()

    await submitEmail(user)
    expect(screen.getByRole("button", { name: "Reset task" })).toHaveAttribute("aria-busy", "true")
    // Enter in the field must not start a second check, and the checked email must stay in it.
    await user.type(screen.getByLabelText("Employee email"), "x{Enter}")
    expect(screen.getByLabelText("Employee email")).toHaveValue(EMAIL)
    expect(fetchMock).toHaveBeenCalledOnce()
    check.resolve(allowed(true))

    const dialog = await screen.findByRole("dialog")
    await user.click(within(dialog).getByRole("button", { name: "Reset task" }))
    expect(within(dialog).getByRole("button", { name: "Reset task" })).toHaveAttribute("aria-busy", "true")
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toBeDisabled()
    expect(screen.queryByText(DONE)).toBeNull()
    write.resolve(allowed(false))
    expect(await screen.findByText(DONE)).toBeInTheDocument()
  })

  it.each([
    [404, "employee_task_not_found", NOT_FOUND],
    [409, "employee_task_started", STARTED],
    [409, "employee_link_mismatch", REFUSED],
    [409, "organization_suspended", REFUSED],
    [422, "validation_error", "Enter a work email."],
  ])("shows a %s %s check next to the field until the email changes", async (status, code, message) => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(failed(status, code))
    renderTeam()

    await submitEmail(user)

    expect(await screen.findByRole("alert")).toHaveTextContent(message)
    expect(screen.getByLabelText("Employee email")).toHaveAccessibleDescription(message)
    expect(screen.queryByRole("dialog")).toBeNull()
    await user.type(screen.getByLabelText("Employee email"), "x")
    expect(screen.queryByRole("alert")).toBeNull()
  })

  it.each([
    [404, "employee_task_not_found", NOT_FOUND],
    [409, "employee_task_started", STARTED],
    [409, "assessment_run_closed", REFUSED],
  ])("closes the dialog when the write gets a %s %s after an allowed check", async (status, code, message) => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValueOnce(allowed(true)).mockResolvedValueOnce(failed(status, code))
    renderTeam()

    await submitEmail(user)
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reset task" }))

    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
    expect(screen.getByLabelText("Employee email")).toHaveAccessibleDescription(message)
    expect(screen.queryByText(DONE)).toBeNull()
  })

  it.each([
    ["503", () => Promise.resolve(failed(503, "unavailable")), UNAVAILABLE],
    ["502", () => Promise.resolve(failed(502, "upstream_invalid")), UNAVAILABLE],
    ["lost connection", () => Promise.reject(new TypeError("fetch failed")), "Could not reach the server. Check your connection and try again."],
    ["401", () => Promise.resolve(failed(401, "unauthorized")), "Your session has ended. Sign in again."],
    ["403", () => Promise.resolve(failed(403, "forbidden")), "You don't have access to do this."],
    ["404 for a hidden page", () => Promise.resolve(failed(404, "not_found")), "Request failed (404). Try again."],
  ])("shows a check that failed with a %s as a failed request, not as a refusal", async (_case, respond, message) => {
    const user = userEvent.setup()
    fetchMock.mockImplementationOnce(respond)
    renderTeam()

    await submitEmail(user)

    expect(await screen.findByRole("alert")).toHaveTextContent(message)
    expect(screen.queryByText(REFUSED)).toBeNull()
    expect(screen.getByLabelText("Employee email")).not.toHaveAttribute("aria-invalid")
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("keeps the dialog open for a second try when the write fails", async () => {
    const user = userEvent.setup()
    fetchMock
      .mockResolvedValueOnce(allowed(true))
      .mockResolvedValueOnce(failed(503, "unavailable"))
      .mockResolvedValueOnce(allowed(false))
    renderTeam()

    await submitEmail(user)
    const dialog = await screen.findByRole("dialog")
    await user.click(within(dialog).getByRole("button", { name: "Reset task" }))

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(UNAVAILABLE)
    expect(screen.queryByText(DONE)).toBeNull()
    expect(screen.queryByText(REFUSED)).toBeNull()
    await user.click(within(dialog).getByRole("button", { name: "Reset task" }))
    expect(await screen.findByText(DONE)).toBeInTheDocument()
  })

  it("scrolls the result and a failed check into view", async () => {
    const user = userEvent.setup()
    const scroll = vi.spyOn(Element.prototype, "scrollIntoView")
    fetchMock.mockResolvedValueOnce(failed(503, "unavailable")).mockResolvedValueOnce(allowed(true)).mockResolvedValueOnce(allowed(false))
    renderTeam()

    await submitEmail(user)
    expect(scroll.mock.contexts).toEqual([await screen.findByRole("alert")])
    await user.click(screen.getByRole("button", { name: "Reset task" }))
    await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reset task" }))

    await screen.findByText(DONE)
    expect(scroll.mock.contexts.at(-1)).toBe(screen.getByText(DONE))
    scroll.mockRestore()
  })

  it("scrolls a refusal into view", async () => {
    const user = userEvent.setup()
    const scroll = vi.spyOn(Element.prototype, "scrollIntoView")
    fetchMock.mockResolvedValueOnce(failed(409, "employee_task_started"))
    renderTeam()

    await submitEmail(user)

    const refusal = await screen.findByText(STARTED)
    expect(scroll).toHaveBeenCalledOnce()
    expect(scroll.mock.contexts[0]).toContainElement(refusal)
    scroll.mockRestore()
  })

  it("does not scroll to an old result when a kept page shows again", async () => {
    const user = userEvent.setup()
    const scroll = vi.spyOn(Element.prototype, "scrollIntoView")
    fetchMock.mockImplementation((_path, init) => Promise.resolve(allowed(JSON.parse(String(init.body)).dry_run)))
    const page = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <OrgPortalTeam members={[]} emailDomain="acme.example" canManage selfEmail="pat.lind@acme.example" />
      </Activity>
    )
    const { rerender } = render(page("visible"))
    const reset = async () => {
      await submitEmail(user)
      await user.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Reset task" }))
      await screen.findByText(DONE)
    }

    await reset()
    expect(scroll).toHaveBeenCalledOnce()
    rerender(page("hidden"))
    rerender(page("visible"))
    expect(screen.getByText(DONE)).toBeVisible()
    expect(scroll).toHaveBeenCalledOnce()
    await reset()
    expect(scroll).toHaveBeenCalledTimes(2)
    scroll.mockRestore()
  })

  it("is hidden from staff who are not org admins", () => {
    renderTeam(false)

    expect(screen.getByRole("heading", { name: "Team" })).toBeInTheDocument()
    expect(screen.queryByRole("heading", { name: "Employees" })).toBeNull()
    expect(screen.queryByLabelText("Employee email")).toBeNull()
    expect(screen.queryByRole("button", { name: "Reset task" })).toBeNull()
  })
})
