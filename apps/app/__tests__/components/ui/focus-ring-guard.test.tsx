import fs from "node:fs"
import path from "node:path"
import { fireEvent, render, screen } from "@testing-library/react"
import { describe, expect, it, vi } from "vitest"

import { Composer } from "@/components/candidate/cowork/chat-composer"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

// In Tailwind 4, `outline-none` sets `--tw-outline-style: none`, and a
// `focus-visible:outline-2` width draws with `outline-style:
// var(--tw-outline-style)`. A class list with both draws no focus ring unless
// it also sets the style on focus (`focus-visible:outline-solid`).

const appRoot = path.resolve(__dirname, "../../..")
const SCAN_ROOTS = ["app", "components", "lib"]
const EXCLUDED_DIRECTORIES = new Set(["__tests__", "node_modules"])

// A quoted, single-quoted or template string literal.
const LITERAL = /"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`/g
const HIDES = /^outline-(?:none|hidden)$/
const WIDTH = /^focus-visible:outline-(?:\d+(?:\.\d+)?|\[(?:length:)?[\d.]+(?:px|rem|em)\]|\(length:[^)]+\))$/
const STYLE = /^focus-visible:outline-(?:solid|dashed|dotted|double)$/

// A box ring shows only while its text field has focus: a focused button in
// the box shows its own ring, not two.
const BOX_RING = /^focus-within:ring-(?:\d+|\[[^\]]+px\])$/
const FIELD_RING = ["has-[textarea:focus]:ring-2", "has-[textarea:focus]:ring-[var(--color-accent)]"]
// The chat composer's source list draws no ring of its own, so the box ring
// shows while the list has focus.
const LIST_RING = ["has-[[role=listbox]:focus]:ring-2", "has-[[role=listbox]:focus]:ring-[var(--color-accent)]"]

function sourceFiles(relativeDirectory: string): string[] {
  const entries = fs.readdirSync(path.join(appRoot, relativeDirectory), { withFileTypes: true })
  return entries.flatMap((entry) => {
    const relativePath = path.join(relativeDirectory, entry.name)
    if (entry.isDirectory()) return EXCLUDED_DIRECTORIES.has(entry.name) ? [] : sourceFiles(relativePath)
    return /\.tsx?$/.test(entry.name) && !/\.test\.tsx?$/.test(entry.name) ? [relativePath] : []
  })
}

function clash(classList: string) {
  const tokens = classList.split(/\s+/)
  return tokens.some((token) => HIDES.test(token)) && tokens.some((token) => WIDTH.test(token))
}

function drawsRing(classList: string) {
  return !clash(classList) || classList.split(/\s+/).some((token) => STYLE.test(token))
}

describe("focus ring guard", () => {
  it("sets the outline style on focus in every class string that hides the outline and declares a focus width", () => {
    const clashing: string[] = []
    const missing: string[] = []
    for (const relativeFile of SCAN_ROOTS.flatMap(sourceFiles)) {
      const source = fs.readFileSync(path.join(appRoot, relativeFile), "utf8")
      for (const match of source.matchAll(LITERAL)) {
        if (!clash(match[0].slice(1, -1))) continue
        const line = source.slice(0, match.index).split("\n").length
        clashing.push(`${relativeFile}:${line}`)
        if (!drawsRing(match[0].slice(1, -1))) missing.push(`${relativeFile}:${line}`)
      }
    }
    // The scan must find the known class strings, so it cannot pass empty.
    expect(clashing.length).toBeGreaterThanOrEqual(5)
    expect(missing).toEqual([])
  })

  it("keeps the focus style after Button and Input merge their classes", () => {
    render(
      <>
        <Button>Save</Button>
        <Input aria-label="Name" />
      </>
    )
    for (const element of [screen.getByRole("button", { name: "Save" }), screen.getByLabelText("Name")]) {
      expect(clash(element.className)).toBe(true)
      expect(drawsRing(element.className)).toBe(true)
    }
  })

  it("draws no box ring on any focus inside: no class string holds a focus-within ring width", () => {
    const boxRings: string[] = []
    for (const relativeFile of SCAN_ROOTS.flatMap(sourceFiles)) {
      const source = fs.readFileSync(path.join(appRoot, relativeFile), "utf8")
      for (const match of source.matchAll(LITERAL)) {
        if (match[0].slice(1, -1).split(/\s+/).some((token) => BOX_RING.test(token))) {
          boxRings.push(`${relativeFile}:${source.slice(0, match.index).split("\n").length}`)
        }
      }
    }
    expect(boxRings).toEqual([])
  })

  it("rings the chat composer and the feedback composer only while the text field has focus", () => {
    render(<Composer onSend={vi.fn()} />)
    const composer = screen.getByLabelText("Ask the AI Assistant").closest("form")!
    expect(composer).toHaveClass(...FIELD_RING)
    const drawer = fs.readFileSync(path.join(appRoot, "components/candidate/feedback-chat.tsx"), "utf8")
    const form = /<form\s+className="([^"]*)"/.exec(drawer)![1].split(/\s+/)
    expect(form).toEqual(expect.arrayContaining(FIELD_RING))
  })

  it("rings the chat composer while its source list has focus", () => {
    const source = { artifactId: "source-brief", name: "sources/brief.csv", ext: "csv", updatedAt: "", href: "#", status: "source" as const }
    const attachments = { sources: [source], attachedIds: [], onChange: vi.fn() }
    render(<Composer onSend={vi.fn()} attachments={attachments} />)
    fireEvent.click(screen.getByRole("button", { name: "Attach sources" }))
    const list = screen.getByRole("listbox", { name: "Sources" })
    const composer = screen.getByLabelText("Ask the AI Assistant").closest("form")!
    expect(list).toHaveFocus()
    expect(composer).toContainElement(list)
    expect(composer).toHaveClass(...LIST_RING)
  })
})
