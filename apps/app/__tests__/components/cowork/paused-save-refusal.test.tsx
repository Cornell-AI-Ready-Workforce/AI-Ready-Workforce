import { readFileSync } from "node:fs"
import { createRef } from "react"

import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { appPath } from "@/__tests__/test-paths"
import { FileViewerPane, type FileViewerPaneHandle } from "@/components/candidate/cowork/file-viewer-pane"
import { CandidateApiError } from "@/lib/aiw/candidate-client"
import type { CandidateWorkspaceArtifact } from "@/lib/aiw/types"

// L743: a save refused because the timer is paused is not a save error. The
// workspace re-reads its state and shows the paused page; the draft stays for
// after Resume. A pause saves the open draft first through the pane's handle.

afterEach(cleanup)

const DECK_HTML = readFileSync(appPath("__tests__/fixtures/deck_v1/sample.html"), "utf8")
const EMAIL = `<!DOCTYPE html>
<html lang="en" data-doc-version="1" data-profile="email"><head><meta charset="utf-8"><title>Re: Q3 West</title></head>
<body><main data-doc><header data-email><p data-field="from" data-id="from">Alex</p><p data-field="to" data-id="to">Dana</p><p data-field="subject" data-id="subject">Re: Q3 West</p></header>
<section data-body><p data-id="b1">Hi Dana,</p></section></main></body></html>`

function pausedRefusal() {
  return new CandidateApiError("The workspace request could not be completed.", 409, "candidate_session_paused")
}

function artifact(title: string, content: string, contentMode: string, revisionNumber = 1): CandidateWorkspaceArtifact {
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: title.split(".").at(-1) ?? "text",
    title,
    status: "active",
    latest_revision_id: `revision-${revisionNumber}`,
    latest_revision: {
      revision_id: `revision-${revisionNumber}`,
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: `artifact-${title}`,
      parent_revision_id: null,
      revision_number: revisionNumber,
      content,
      content_hash: "a".repeat(64),
      metadata: { path: `outputs/${title}`, content_mode: contentMode },
      created_by_actor: "assistant",
      created_from_changeset_id: null,
      created_at: "2026-12-13T10:00:00Z",
    },
    created_by_actor: "assistant",
    created_at: "2026-12-13T10:00:00Z",
    updated_at: "2026-12-13T10:00:00Z",
  })
}

function pane(file: CandidateWorkspaceArtifact, onSave: Parameters<typeof FileViewerPane>[0]["onSave"]) {
  const ref = createRef<FileViewerPaneHandle>()
  render(<FileViewerPane ref={ref} artifact={file} requestedTitle={file.title} loading={false} error={null} editable onSave={onSave} onClose={vi.fn()} />)
  return ref
}

// Lets the refused save settle before the assertions read the pane.
async function settle() {
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)))
}

function typeInTextDraft(value: string) {
  fireEvent.change(screen.getByRole("textbox", { name: "Work for memo.txt" }), { target: { value } })
}

describe("a save refused while the timer is paused", () => {
  it("keeps a text draft and shows no alert", async () => {
    const onSave = vi.fn().mockRejectedValue(pausedRefusal())
    pane(artifact("memo.txt", "Before", "full"), onSave)
    typeInTextDraft("Typed before the pause")
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    await settle()

    expect(screen.queryByRole("alert")).toBeNull()
    expect(screen.getByRole("button", { name: /^Save/ })).not.toHaveTextContent("Retry Save")
    expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Typed before the pause")
  })

  it("keeps an output draft and shows no alert", async () => {
    const onSave = vi.fn().mockRejectedValue(pausedRefusal())
    pane(artifact("reply.html", EMAIL, "output_html_v1"), onSave)
    const greeting = screen.getByTestId("output-page").shadowRoot!.querySelector('[data-id="b1"]') as HTMLElement
    fireEvent.click(greeting)
    ;(greeting.firstChild as Text).data = "Hi Dana and team,"
    fireEvent.input(greeting)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    await settle()

    expect(screen.queryByRole("alert")).toBeNull()
    expect(greeting).toHaveTextContent("Hi Dana and team,")
  })

  it("keeps a deck draft and shows no alert", async () => {
    const onSave = vi.fn().mockRejectedValue(pausedRefusal())
    pane(artifact("plan.html", DECK_HTML, "deck_html_v1"), onSave)
    fireEvent.click(screen.getByRole("button", { name: "Slide 3" }))
    const bullet = screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s3-b2"]') as HTMLElement
    fireEvent.click(bullet)
    ;(bullet.lastChild as Text).data = " roles open longer than 90 days"
    fireEvent.input(bullet)
    fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    await vi.waitFor(() => expect(onSave).toHaveBeenCalledTimes(1))
    await settle()

    expect(screen.queryByRole("alert")).toBeNull()
    expect(bullet).toHaveTextContent("90 days")
  })
})

describe("the pane's draft save before a pause", () => {
  it("has nothing to save while the draft is clean", () => {
    const ref = pane(artifact("memo.txt", "Before", "full"), vi.fn())
    expect(ref.current!.saveDraft()).toBeNull()
  })

  it("saves a changed text draft and answers that it saved", async () => {
    const onSave = vi.fn().mockResolvedValue({ artifact: artifact("memo.txt", "Typed before the pause", "full", 2) })
    const ref = pane(artifact("memo.txt", "Before", "full"), onSave)
    typeInTextDraft("Typed before the pause")
    let saved: boolean | null = null
    await act(async () => {
      saved = await ref.current!.saveDraft()
    })

    expect(saved).toBe(true)
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ content: "Typed before the pause" }))
  })

  it("answers that it did not save, and the pane shows its own error, when the save fails", async () => {
    const onSave = vi.fn().mockRejectedValue(new CandidateApiError("The workspace request could not be completed.", 500, "candidate_request_failed"))
    const ref = pane(artifact("memo.txt", "Before", "full"), onSave)
    typeInTextDraft("Typed before the pause")
    let saved: boolean | null = null
    await act(async () => {
      saved = await ref.current!.saveDraft()
    })

    expect(saved).toBe(false)
    expect(screen.getByRole("alert")).toHaveTextContent("The workspace request could not be completed.")
  })
})

describe("a draft save that fails while History is open", () => {
  const failingSave = () => vi.fn().mockRejectedValue(new CandidateApiError("The workspace request could not be completed.", 500, "candidate_request_failed"))

  it("goes back to the text editor with the error and Retry Save, after a pause and after Cmd+S", async () => {
    const ref = pane(artifact("memo.txt", "Before", "full"), failingSave())
    typeInTextDraft("Typed before the pause")
    const saves = [
      () => ref.current!.saveDraft(),
      () => fireEvent.keyDown(screen.getByRole("region", { name: "History" }), { key: "s", metaKey: true }),
    ]
    for (const save of saves) {
      fireEvent.click(screen.getByRole("button", { name: "History" }))
      expect(screen.queryByRole("textbox")).toBeNull()
      await act(async () => {
        await save()
      })
      await settle()

      expect(screen.queryByRole("region", { name: "History" })).toBeNull()
      expect(screen.getByRole("alert")).toHaveTextContent("The workspace request could not be completed.")
      expect(screen.getByRole("button", { name: /^Retry Save/ })).toBeInTheDocument()
      expect(screen.getByRole("textbox", { name: "Work for memo.txt" })).toHaveValue("Typed before the pause")
    }
  })

  it("goes back to the output editor with the error, after a Send", async () => {
    const ref = pane(artifact("reply.html", EMAIL, "output_html_v1"), failingSave())
    const greeting = screen.getByTestId("output-page").shadowRoot!.querySelector('[data-id="b1"]') as HTMLElement
    fireEvent.click(greeting)
    ;(greeting.firstChild as Text).data = "Hi Dana and team,"
    fireEvent.input(greeting)
    fireEvent.click(screen.getByRole("button", { name: "History" }))
    await act(async () => {
      await ref.current!.saveHostDraft()
    })

    expect(screen.getByRole("alert")).toBeInTheDocument()
    expect(screen.getByTestId("output-page").shadowRoot!.querySelector('[data-id="b1"]')).toHaveTextContent("Hi Dana and team,")
  })

  const drafts = [
    ["text", artifact("memo.txt", "Before", "full"), () => typeInTextDraft("Typed before the pause")],
    ["deck", artifact("plan.html", DECK_HTML, "deck_html_v1"), () => {
      const title = screen.getByTestId("deck-canvas").firstElementChild!.shadowRoot!.querySelector('[data-id="s1-title"]') as HTMLElement
      fireEvent.click(title)
      ;(title.lastChild as Text).data = "Typed before the pause"
      fireEvent.input(title)
    }],
    ["output", artifact("reply.html", EMAIL, "output_html_v1"), () => {
      const greeting = screen.getByTestId("output-page").shadowRoot!.querySelector('[data-id="b1"]') as HTMLElement
      fireEvent.click(greeting)
      ;(greeting.firstChild as Text).data = "Hi Dana and team,"
      fireEvent.input(greeting)
    }],
  ] as const
  it.each(drafts.flatMap(([kind, file, typeInDraft]) => [
    { kind, file, typeInDraft, trigger: "a pause" },
    { kind, file, typeInDraft, trigger: "Save" },
  ]))("goes back to the $kind editor with the error when History opened while the save of $trigger ran", async ({ file, typeInDraft, trigger }) => {
    let failSave = (_error: Error) => {}
    const ref = pane(file, vi.fn(() => new Promise<never>((_resolve, reject) => {
      failSave = reject
    })))
    typeInDraft()
    if (trigger === "Save") fireEvent.click(screen.getByRole("button", { name: /^Save/ }))
    else act(() => void ref.current!.saveDraft())
    fireEvent.click(screen.getByRole("button", { name: "History" }))
    expect(screen.getByRole("region", { name: "History" })).toBeInTheDocument()
    await act(async () => {
      failSave(new CandidateApiError("The workspace request could not be completed.", 500, "candidate_request_failed"))
    })
    await settle()

    expect(screen.queryByRole("region", { name: "History" })).toBeNull()
    expect(screen.getByRole("alert")).toHaveTextContent("The workspace request could not be completed.")
    expect(screen.getByRole("button", { name: /^Retry Save/ })).toBeInTheDocument()
  })

  it("stays in History when the save succeeds", async () => {
    const ref = pane(artifact("memo.txt", "Before", "full"), vi.fn().mockResolvedValue({ artifact: artifact("memo.txt", "Typed", "full", 2) }))
    typeInTextDraft("Typed")
    fireEvent.click(screen.getByRole("button", { name: "History" }))
    await act(async () => {
      await ref.current!.saveDraft()
    })

    expect(screen.getByRole("region", { name: "History" })).toBeInTheDocument()
  })
})
