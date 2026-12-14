import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import { MAIL_CSS } from "@/components/candidate/cowork/profiles/email"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

// L742: an email output's From named "[You]" shows as the sender line "me", with
// a person icon in the avatar. A click on the sender line starts no edit, and a
// save never writes "me" into the stored From.
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const FROM = "[You] &lt;you@xpo-example.com&gt;"

function htmlEmail(from: string): CandidateWorkspaceArtifact {
  const content = `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="email"><head><meta charset="utf-8"><title>Out</title></head><body><main data-doc><header data-email><p data-field="from" data-id="from">${from}</p><p data-field="to" data-id="to">Jordan Ellis</p><p data-field="subject" data-id="subject">Welcome</p></header><section data-body><p data-id="p1">Hi Jordan,</p></section></main></body></html>`
  return served({
    artifact_id: "artifact-out",
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: "html",
    title: "out.html",
    status: "active",
    latest_revision_id: "revision-1",
    latest_revision: {
      revision_id: "revision-1",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: "artifact-out",
      parent_revision_id: null,
      revision_number: 1,
      content,
      content_hash: "1".repeat(64),
      metadata: { path: "outputs/out.html", content_mode: "output_html_v1" },
      created_by_actor: "assistant",
      created_from_changeset_id: null,
      created_at: "2026-11-02T10:31:00Z",
    },
    created_by_actor: "assistant",
    created_at: "2026-11-02T10:31:00Z",
    updated_at: "2026-11-02T10:31:00Z",
  })
}

function pane(artifact: CandidateWorkspaceArtifact, onSave = vi.fn()) {
  render(<FileViewerPane artifact={artifact} requestedTitle={artifact.title} loading={false} error={null} editable onSave={onSave} onReadLatestArtifact={vi.fn()} onClose={vi.fn()} />)
  return screen.getByTestId("output-page").shadowRoot!
}

// jsdom stand-in for the cascade: a node is hidden when a display:none rule of the mail look about the sender line matches it.
const HIDING = MAIL_CSS.split("\n").filter((rule) => rule.includes('"me-from"]') && rule.includes("display:none")).map((rule) => rule.slice(0, rule.indexOf("{")))
const shown = (node: Element) => !HIDING.some((selector) => node.matches(selector))

function drawn(page: ShadowRoot) {
  return Array.from(page.querySelectorAll("header[data-email] > [data-aiw-render]"), (node) => [node.getAttribute("data-aiw-render"), node.getAttribute("data-aiw-text")])
}

describe("an html email output sent from [You]", () => {
  it("draws the sender line \"me\" before the stored From and a person avatar, and starts no edit on a click on either", () => {
    const page = pane(htmlEmail(FROM))
    expect(drawn(page).slice(0, 2)).toEqual([["avatar", "Y"], ["me-from", null]])
    expect(page.querySelector('[data-aiw-render="me-from"]')!.nextElementSibling).toBe(page.querySelector('[data-field="from"]'))

    fireEvent.click(page.querySelector('[data-aiw-render="me-from"]')!)
    fireEvent.click(page.querySelector('[data-aiw-render="avatar"]')!)
    expect(page.querySelector("[contenteditable]")).toBeNull()

    // To, the subject and the body stay editable.
    for (const id of ["to", "subject", "p1"]) {
      fireEvent.click(page.querySelector(`[data-id="${id}"]`)!)
      expect(page.querySelector(`[data-id="${id}"]`)).toHaveAttribute("contenteditable", "true")
    }
  })

  it("saves the edited subject only and leaves the stored From as it was", async () => {
    // The save stays in flight: the request it sends is what counts here.
    const onSave = vi.fn<(payload: { ops: unknown[] }) => Promise<never>>(() => new Promise(() => {}))
    const page = pane(htmlEmail(FROM), onSave)
    const subject = page.querySelector('[data-id="subject"]') as HTMLElement
    fireEvent.click(subject)
    subject.textContent = "Welcome to the team"
    fireEvent.input(subject)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))

    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    expect(onSave.mock.calls[0][0].ops).toEqual([{ kind: "set_text", id: "subject", expected_text: "Welcome", html: "Welcome to the team" }])
    expect(page.querySelector('[data-field="from"]')!.textContent).toBe("[You] <you@xpo-example.com>")
    expect(drawn(page).slice(0, 2)).toEqual([["avatar", "Y"], ["me-from", null]])
  })

  it("shows any other From as stored, with its initials, and still edits it", () => {
    const page = pane(htmlEmail("Alex Rivera &lt;alex@xpo-example.com&gt;"))
    expect(drawn(page)[0]).toEqual(["avatar", "AR"])
    expect(page.querySelector('[data-aiw-render="me-from"]')).toBeNull()
    fireEvent.click(page.querySelector('[data-id="from"]')!)
    expect(page.querySelector('[data-id="from"]')).toHaveAttribute("contenteditable", "true")
  })

  it("keeps a From typed to [You] on screen and in edit, and shows \"me\" once its edit ends", () => {
    const page = pane(htmlEmail("Alex Rivera &lt;alex@xpo-example.com&gt;"))
    const from = page.querySelector('[data-id="from"]') as HTMLElement
    fireEvent.click(from)
    from.textContent = "[You] <me@x.com>"
    fireEvent.input(from)

    const me = page.querySelector('[data-aiw-render="me-from"]')!
    expect(from).toHaveAttribute("contenteditable", "true")
    expect(page.activeElement).toBe(from)
    expect(from.textContent).toBe("[You] <me@x.com>")
    expect([shown(from), shown(me)]).toEqual([true, false])
    expect(drawn(page)[0]).toEqual(["avatar", "Y"])

    fireEvent.click(page.querySelector('[data-id="p1"]')!)
    expect([shown(from), shown(me)]).toEqual([false, true])
    expect(from.textContent).toBe("[You] <me@x.com>")
  })
})
