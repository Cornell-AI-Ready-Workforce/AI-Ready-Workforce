// @vitest-environment jsdom

import { describe, expect, it, vi } from "vitest"

import { ERROR_PAGE_COPY } from "@/lib/error-page-copy"
import { renderStatusPage, type StatusPageKind } from "@/lib/error-page-html"

function parse(html: string): Document {
  return new DOMParser().parseFromString(html, "text/html")
}

describe("renderStatusPage", () => {
  it.each<StatusPageKind>(["unavailable", "wrong-organization"])("renders a standalone %s document with the approved copy", (kind) => {
    const html = renderStatusPage(kind)
    const copy = ERROR_PAGE_COPY[kind]
    const doc = parse(html)

    expect(html.startsWith("<!DOCTYPE html>\n<html lang=\"en\">")).toBe(true)
    expect(html.trimEnd().endsWith("</html>")).toBe(true)
    expect(doc.title).toBe(copy.title)
    expect(doc.querySelector("h1")?.textContent).toBe(copy.heading)
    expect(doc.getElementById("body")?.textContent).toBe(copy.body)
    expect(doc.querySelector("button")?.textContent).toBe(copy.action)
    expect(doc.querySelector(".code")?.textContent).toBe(copy.code)
    expect(doc.querySelector("link[rel=stylesheet], script[src]")).toBeNull()
    expect(html).not.toContain("AIW_API_BASE_URL")
  })

  it("escapes the sign-in URL into an attribute without injecting markup", () => {
    const signInUrl = `/sign-in?next="><img src=x onerror=alert(1)>&a='b'`
    const html = renderStatusPage("wrong-organization", { signInUrl })

    expect(html).not.toContain(signInUrl)
    const doc = parse(html)
    expect(doc.getElementById("action")?.getAttribute("data-next")).toBe(signInUrl)
    expect(doc.querySelectorAll("img")).toHaveLength(1)
  })

  it.each(["/sign-in", "https://idp.example.com/sso?org=acme"])("accepts the sign-in URL %s", (signInUrl) => {
    const doc = parse(renderStatusPage("wrong-organization", { signInUrl }))
    expect(doc.getElementById("action")?.getAttribute("data-next")).toBe(signInUrl)
  })

  it.each([
    "javascript:alert(1)",
    "//evil.example/sign-in",
    "/\\evil.example",
    "/\t/evil.example",
    "/\r/evil.example",
    "/\n/evil.example",
    "https://idp.example.com/\tsso",
    "http://evil.example/sign-in",
    "data:text/html,x",
    "sign-in",
  ])(
    "rejects the sign-in URL %s",
    (signInUrl) => {
      expect(() => renderStatusPage("wrong-organization", { signInUrl })).toThrow(TypeError)
    },
  )
})

describe("wrong-organization sign-out script", () => {
  // Runs the page's inline script against its own markup with a stub window,
  // because jsdom does not implement navigation.
  function mount(signInUrl: string | null) {
    const doc = parse(renderStatusPage("wrong-organization", { signInUrl }))
    document.body.innerHTML = doc.body.innerHTML
    const location = { assign: vi.fn(), reload: vi.fn() }
    let resolve: (response: { ok: boolean }) => void = () => {}
    let reject: (error: Error) => void = () => {}
    const fetchMock = vi.fn(() => new Promise((res, rej) => { resolve = res; reject = rej }))
    const script = doc.querySelector("script")?.textContent ?? ""
    new Function("window", "document", "fetch", script)({ location }, document, fetchMock)
    const button = document.getElementById("action") as HTMLButtonElement
    function settle(outcome: "ok" | "refused" | "offline") {
      if (outcome === "offline") reject(new TypeError("offline"))
      else resolve({ ok: outcome === "ok" })
    }
    return { button, location, fetchMock, settle }
  }

  const copy = ERROR_PAGE_COPY["wrong-organization"]

  it("signs out, shows the pending label, then opens the sign-in URL", async () => {
    const { button, location, fetchMock, settle } = mount("/sign-in")
    button.click()

    expect(fetchMock).toHaveBeenCalledWith("/api/staff-auth/session", expect.objectContaining({ method: "DELETE" }))
    expect(button.disabled).toBe(true)
    expect(button.textContent).toBe(copy.pendingAction)
    settle("ok")
    await vi.waitFor(() => expect(location.assign).toHaveBeenCalledWith("/sign-in"))
    expect(location.reload).not.toHaveBeenCalled()
  })

  it("reloads the current URL when no sign-in URL is given", async () => {
    const { button, location, settle } = mount(null)
    button.click()
    settle("ok")
    await vi.waitFor(() => expect(location.reload).toHaveBeenCalledOnce())
    expect(location.assign).not.toHaveBeenCalled()
  })

  it.each(["refused", "offline"] as const)("shows the failure line and re-enables the button when the sign-out is %s", async (outcome) => {
    const { button, location, settle } = mount("/sign-in")
    button.click()
    settle(outcome)

    await vi.waitFor(() => expect(document.getElementById("body")?.textContent).toBe(copy.failure))
    expect(button.disabled).toBe(false)
    expect(button.textContent).toBe(copy.action)
    expect(location.assign).not.toHaveBeenCalled()
  })
})
