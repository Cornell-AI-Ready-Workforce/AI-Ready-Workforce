import { act, cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { normalizeQuote, sourceSelectionPosition } from "@/components/candidate/cowork/formats/source-quote"
import { SourceView } from "@/components/candidate/cowork/formats/source-view"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const SOURCE = `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Q3 dashboard</title>
</head>
<body><p>West closed Q3 at $1.42M.</p></body>
</html>`

describe("normalizeQuote", () => {
  // Expected values from the server's normalize_quote (apps/api/app/core/source_html.py).
  it.each([
    ["Python whitespace the server collapses", "\u001ca\u0085b\u001fc d e　", "a b c d e"],
    ["U+FEFF and U+200B, which are not whitespace there", "﻿ a​b ", "﻿ a​b"],
    ["NFC before collapsing", "  é\t\n x  ", "é x"],
  ])("matches the server for %s", (_, quote, normalized) => {
    expect(normalizeQuote(quote)).toBe(normalized)
  })
})

describe("the source Add to chat toolbar", () => {
  const box = (left: number, top: number, right: number, bottom: number) => ({ left, top, right, bottom })

  it("has no place when the visible frame cannot hold it", () => {
    const line = box(10, 50, 60, 70)
    expect(sourceSelectionPosition({ quote: "West", rect: line, firstLine: line, lastLine: line, frame: box(0, 40, 100, 300) })).toBeNull()
    expect(sourceSelectionPosition({ quote: "West", rect: line, firstLine: line, lastLine: line, frame: box(0, 40, 400, 60) })).toBeNull()
    expect(sourceSelectionPosition({ quote: "West", rect: line, firstLine: line, lastLine: line, frame: box(0, 0, 400, 300) })).not.toBeNull()
  })

  async function selectInFrame() {
    const source = served({
      artifact_id: "artifact-dash",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_type: "html",
      title: "dashboard.html",
      status: "source",
      latest_revision_id: "revision-a",
      latest_revision: {
        revision_id: "revision-a",
        tenant_id: "tenant-a",
        session_id: "session-a",
        artifact_id: "artifact-dash",
        parent_revision_id: null,
        revision_number: 1,
        content: SOURCE,
        content_hash: "a".repeat(64),
        metadata: { path: "sources/dashboard.html", content_mode: "source_html_v1" },
        created_by_actor: "system",
        created_from_changeset_id: null,
        created_at: "2026-11-02T10:31:00Z",
      },
      created_by_actor: "system",
      created_at: "2026-11-02T10:31:00Z",
      updated_at: "2026-11-02T10:31:00Z",
    })
    render(<SourceView artifact={source} onAddContext={vi.fn()} />)
    const frame = screen.getByTitle("dashboard.html") as HTMLIFrameElement
    const postMessage = vi.spyOn(frame.contentWindow!, "postMessage").mockImplementation(() => {})
    await act(() => new Promise<void>((resolve) => setImmediate(resolve)))
    const frameRect = vi.spyOn(frame, "getBoundingClientRect").mockReturnValue(DOMRect.fromRect({ x: 100, y: 100, width: 600, height: 400 }))
    Object.defineProperties(frame, { clientWidth: { value: 600 }, clientHeight: { value: 400 } })
    const send = (data: unknown) =>
      act(() => {
        window.dispatchEvent(new MessageEvent("message", { data, origin: "null", source: frame.contentWindow }))
      })
    fireEvent.load(frame)
    const nonce = (postMessage.mock.calls.map(([message]) => message as { type: string; nonce: string }).filter((message) => message.type === "aiw:hello").at(-1))!.nonce
    send({ type: "aiw:ready", nonce })
    const line = { x: 20, y: 130, width: 200, height: 20 }
    send({ type: "aiw:selection", nonce, quote: "West closed Q3", rect: line, first_line: line, last_line: line })
    return { frameRect }
  }
  const toolbar = () => screen.queryByRole("button", { name: "Add to chat" })?.closest<HTMLElement>("[data-context-selection-action]")

  it("stays when another element scrolls", async () => {
    await selectInFrame()
    expect(toolbar()).toBeInTheDocument()

    // The conversation panel auto-scrolls; the frame and its selection do not move.
    const panel = document.body.appendChild(document.createElement("div"))
    act(() => {
      panel.dispatchEvent(new Event("scroll"))
    })
    expect(toolbar()).toBeInTheDocument()
  })

  it("follows the frame when the page scrolls, and goes when the selection leaves the view", async () => {
    const { frameRect } = await selectInFrame()
    const top = parseFloat(toolbar()!.style.top)

    frameRect.mockReturnValue(DOMRect.fromRect({ x: 100, y: 40, width: 600, height: 400 }))
    act(() => {
      window.dispatchEvent(new Event("scroll"))
    })
    expect(parseFloat(toolbar()!.style.top)).toBe(top - 60)

    frameRect.mockReturnValue(DOMRect.fromRect({ x: 100, y: -1000, width: 600, height: 400 }))
    act(() => {
      window.dispatchEvent(new Event("scroll"))
    })
    expect(toolbar()).toBeUndefined()
  })
})
