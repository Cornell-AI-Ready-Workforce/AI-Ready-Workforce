import { render, screen } from "@testing-library/react"
import { describe, expect, it } from "vitest"

import { ChatThread, type CoworkConversationRenderItem } from "@/components/candidate/cowork/chat-thread"
import { messageDomId } from "@/components/candidate/cowork/dom-ids"
import { Prose } from "@/components/ui/prose"

// A long unbroken string, such as a link, stays inside the chat column
// (DESIGN.md § Conversation and composer). The message text wraps with
// overflow-wrap: anywhere: a string breaks inside itself only when it cannot
// fit on a line, and its full width no longer sets the bubble's minimum
// width. The chat log's root sets the rule for every item in it; Prose sets it
// for Assistant text outside the log (the feedback drawer). jsdom has no
// layout, so these tests pin the class that sets the rule. The width proof,
// and the proof that normal words stay whole, is a real-browser check (fix C
// report).
const LINK = "https://docs.example.com/spreadsheets/d/1aB2cD3eF4gH5iJ6kL7mN8oP9qR0sT1uV2wX3yZ4aB5cD6eF7gH8iJ9kL0mN1oP2qR3sT4uV5wX6/edit#gid=0123456789"

const WRAP_CLASSES = ["wrap-anywhere", "break-words", "wrap-break-word", "break-all"]

// The overflow-wrap class nearest to the text, on the element or its ancestors.
function wrapClassOf(element: Element | null): string | null {
  for (let node = element; node; node = node.parentElement) {
    const found = WRAP_CLASSES.find((name) => node.classList.contains(name))
    if (found) return found
  }
  return null
}

function renderMessages(items: CoworkConversationRenderItem[]) {
  return render(<ChatThread items={items} assistantName="AI Assistant" />)
}

describe("ChatThread long unbroken strings", () => {
  it("wraps a long link in a user message anywhere it must, inside the bubble", () => {
    renderMessages([
      { kind: "message", message: { id: "msg-link", role: "user", body: `Read this first: ${LINK}`, createdAt: "10:00 AM" } },
    ])
    const text = screen.getByText(`Read this first: ${LINK}`)
    expect(text.closest(`#${messageDomId("msg-link")}`)).not.toBeNull()
    expect(wrapClassOf(text)).toBe("wrap-anywhere")
  })

  it("wraps a long link in an Assistant message anywhere it must, in prose and inline code", () => {
    renderMessages([
      { kind: "message", message: { id: "msg-reply", role: "assistant", body: `The report is at ${LINK}\n\nRun \`${LINK}\` again.`, createdAt: "10:01 AM" } },
    ])
    const paragraph = screen.getByText(`The report is at ${LINK}`)
    expect(paragraph.closest(`#${messageDomId("msg-reply")}`)).not.toBeNull()
    expect(wrapClassOf(paragraph)).toBe("wrap-anywhere")
    expect(wrapClassOf(screen.getByText(LINK, { selector: "code" }))).toBe("wrap-anywhere")
  })

  it("wraps a long link in an AI change card's note and a step of a turn's progress", () => {
    renderMessages([
      {
        kind: "change_set",
        stream_position: 3,
        occurred_at: new Date(2026, 9, 14, 18, 31).toISOString(),
        request_message_id: "request-1",
        note: `Updated the plan from ${LINK}`,
        display_state: "applied",
        chat_opened_at: null,
        changeset: { changeset_id: "changeset-1" },
        changed_artifacts: [],
      } as unknown as CoworkConversationRenderItem,
      { kind: "live_turn", assistantTurnId: "turn-1", startedAt: Date.now(), steps: [{ kind: "tool", label: `Reading ${LINK}`, started_at: new Date().toISOString(), ended_at: null }] },
    ])
    expect(wrapClassOf(screen.getByText(`Updated the plan from ${LINK}`))).toBe("wrap-anywhere")
    expect(wrapClassOf(screen.getByText(`Reading ${LINK}`))).toBe("wrap-anywhere")
  })

  it("keeps a sent message with a long attached file name inside the column", () => {
    // The message is never wider than the column, so the chip's name shortens
    // with an ellipsis instead of widening the conversation; the full name
    // shows on hover, as in the file lists.
    const name = "Quarterly maintenance schedule for the riverside depot and annex - draft 3.pdf"
    render(
      <ChatThread
        items={[{ kind: "message", message: { id: "msg-files", role: "user", body: "Which one lists the roof work?", createdAt: "10:00 AM", attachedArtifactIds: ["file-1"] } }]}
        assistantName="AI Assistant"
        artifactById={new Map([["file-1", { name: `sources/${name}`, ext: "pdf" }]])}
      />,
    )
    const chipName = screen.getByText(name)
    expect(chipName).toHaveClass("truncate")
    expect(chipName).toHaveAttribute("title", name)
    expect(document.getElementById(messageDomId("msg-files"))).toHaveClass("max-w-[min(660px,100%)]")
  })

  it("wraps a long link in Assistant text outside the chat log, as in the feedback drawer", () => {
    render(<Prose body={`See ${LINK}`} variant="report" />)
    expect(wrapClassOf(screen.getByText(`See ${LINK}`))).toBe("wrap-anywhere")
  })
})
