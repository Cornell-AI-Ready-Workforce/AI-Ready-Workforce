import { existsSync, readdirSync, readFileSync } from "node:fs"
import path from "node:path"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { served } from "@/__tests__/factories/server-format"
import { FileViewerPane } from "@/components/candidate/cowork/file-viewer-pane"
import type { CandidateWorkspaceArtifact, CandidateWorkspaceDocumentV1 } from "@/lib/aiw/types"

const repoRoot = path.resolve(__dirname, "../../../../..")
const exampleRoots = ["generator-smoke", "deck-smoke"]
  .map((example) => path.join(repoRoot, "examples/assessments/mint-manifests", example, "materials"))
const fixtureRoot = path.join(repoRoot, "apps/api/tests/fixtures/document_v1")

function discover(folder: "inputs" | "templates") {
  return exampleRoots.flatMap((materialsRoot) => readdirSync(materialsRoot, { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .flatMap((attempt) => readdirSync(path.join(materialsRoot, attempt.name, folder))
      .filter((name) => !name.endsWith(".metadata.yaml"))
      .map((name) => path.join(materialsRoot, attempt.name, folder, name))))
    .sort()
}

// The flat key: value sidecar beside a material; the fixtures have none.
function sidecar(file: string): Record<string, string> {
  const sidecarPath = `${file}.metadata.yaml`
  if (!existsSync(sidecarPath)) return {}
  return Object.fromEntries(readFileSync(sidecarPath, "utf8").split("\n").flatMap((line) => {
    const match = /^([a-z_]+):\s*(.*?)\s*(?:\s#.*)?$/.exec(line)
    return match && match[2] !== "null" ? [[match[1], match[2]]] : []
  }))
}

const sources = discover("inputs")
const outputs = discover("templates")
const fixtures = ["assistant_email_draft.json", "assistant_plan_draft.json"]
  .map((name) => path.join(fixtureRoot, name))

function content(file: string): unknown {
  const raw = readFileSync(file, "utf8")
  return raw.trimStart().startsWith("{") ? JSON.parse(raw) : raw
}

function documentV1(value: unknown): CandidateWorkspaceDocumentV1 | null {
  return value && typeof value === "object" && "schema_version" in value && value.schema_version === "document_v1"
    ? value as CandidateWorkspaceDocumentV1
    : null
}

// As seeding builds it: the sidecar's artifact type, content mode and presentation type.
function artifact(file: string, status: "source" | "active"): CandidateWorkspaceArtifact {
  const title = path.basename(file)
  const metadata = sidecar(file)
  return served({
    artifact_id: `artifact-${title}`,
    tenant_id: "tenant-a",
    session_id: "session-a",
    artifact_type: metadata.artifact_type ?? path.extname(title).slice(1),
    title,
    status,
    latest_revision_id: "revision-a",
    latest_revision: {
      revision_id: "revision-a",
      tenant_id: "tenant-a",
      session_id: "session-a",
      artifact_id: `artifact-${title}`,
      parent_revision_id: null,
      revision_number: 1,
      content: content(file),
      content_hash: "sha256:test",
      metadata: {
        path: title,
        ...(metadata.id ? { material_id: metadata.id } : {}),
        ...(metadata.content_mode ? { content_mode: metadata.content_mode } : {}),
        ...(metadata.presentation_type ? { presentation_type: metadata.presentation_type } : {}),
      },
      created_by_actor: "system",
      created_from_changeset_id: null,
      created_at: "2026-09-02T12:00:00Z",
    },
    created_by_actor: "system",
    created_at: "2026-09-02T12:00:00Z",
    updated_at: "2026-09-02T12:00:00Z",
  })
}

// An output_html_v1 file in the deck profile, as the server resolves it.
const isDeck = (file: string) => artifact(file, "active").profile === "deck"
const documentOutputs = outputs.filter((file) => !isDeck(file))
const deckOutputs = outputs.filter(isDeck)

function open(file: string, status: "source" | "active", editable = false) {
  return render(<FileViewerPane artifact={artifact(file, status)} requestedTitle={path.basename(file)}
    loading={false} error={null} editable={editable} onSave={editable ? vi.fn() : undefined} onClose={vi.fn()} />)
}

const normalized = (value: string) => value.replace(/\s+/g, " ").trim()

// The visible text of a plain-text material: each CSV cell; each Markdown line
// without its heading, list or table syntax.
function plainTextSegments(file: string, raw: string): string[] {
  if (file.endsWith(".csv")) return raw.split("\n").flatMap((line) => line.split(",")).map((cell) => cell.trim()).filter(Boolean)
  return raw.split("\n").flatMap((line) => {
    const text = line.replace(/^\s*(?:#+|[-*]|\d+\.)\s+/, "").trim()
    if (!text || /^\|?[\s|:-]+\|?$/.test(text)) return []
    return text.startsWith("|") ? text.split("|").map((cell) => cell.trim()).filter(Boolean) : [text]
  })
}

// An output_html_v1 page draws in its shadow root: each authored element's text shows there.
function assertOutputRendered(file: string, html: string) {
  const authored = new DOMParser().parseFromString(html, "text/html")
  const rendered = normalized(screen.getByTestId("output-page").shadowRoot!.textContent ?? "")
  const texts = Array.from(authored.querySelectorAll("main [data-id]"), (element) => normalized(element.textContent ?? "")).filter(Boolean)
  expect(texts.length, path.relative(repoRoot, file)).toBeGreaterThan(0)
  for (const text of texts) expect(rendered, path.relative(repoRoot, file)).toContain(text)
}

async function assertRendered(file: string) {
  const value = content(file)
  if (artifact(file, "active").format === "output_html_v1") return assertOutputRendered(file, value as string)
  const model = documentV1(value)
  const textareas = [...document.querySelectorAll("textarea")].map((node) => node.value).join(" ")
  const rendered = normalized(`${document.body.textContent ?? ""} ${textareas}`)
  for (const block of model?.blocks ?? []) {
    if (block.text.trim()) expect(rendered, path.relative(repoRoot, file)).toContain(normalized(block.text))
  }
  if (typeof value === "string") {
    const segments = plainTextSegments(file, value)
    expect(segments.length, path.relative(repoRoot, file)).toBeGreaterThan(0)
    for (const segment of segments) expect(rendered, path.relative(repoRoot, file)).toContain(normalized(segment))
  }
  expect(document.body.textContent, path.relative(repoRoot, file)).not.toContain('"block_type"')
  for (const cell of screen.queryAllByRole("cell")) expect(cell.textContent).not.toContain("\t")

  const tablist = screen.queryByRole("tablist", { name: "Workbook sheets" })
  if (!tablist) return
  const names = within(tablist).getAllByRole("tab").map((tab) => tab.textContent ?? "")
  for (const name of names) {
    fireEvent.click(within(tablist).getByRole("tab", { name }))
    await waitFor(() => expect(screen.queryByRole("status", { name: "Loading sheet" })).toBeNull())
    for (const cell of screen.queryAllByRole("cell")) {
      const wraps = cell.classList.contains("whitespace-normal")
      const shortNowrap = cell.classList.contains("whitespace-nowrap") && (cell.textContent?.length ?? 0) <= 24
      expect(wraps || shortNowrap, `${path.relative(repoRoot, file)}: ${cell.textContent}`).toBe(true)
      expect(cell.textContent).not.toContain("\t")
    }
  }
}

afterEach(cleanup)

describe("public sample material render parity", () => {
  it("discovers the complete pinned corpus", () => {
    expect(sources.map((file) => path.basename(file)).sort()).toEqual(["queue.csv", "refund_policy.md", "workforce_brief.md"])
    expect(outputs.map((file) => path.basename(file)).sort()).toEqual(["decision_email.md", "decision_memo.md", "manager_email.md", "workforce_plan.html"])
    expect(deckOutputs.map((file) => path.basename(file))).toEqual(["workforce_plan.html"])
    expect(fixtures).toHaveLength(2)
  })

  it.each(sources)("renders source %s", async (file) => {
    open(file, "source")
    await assertRendered(file)
  })

  // Every slide, table cell and speaker note through the renderer's shadow DOM
  // and the Notes control, against the authored file.
  it.each(deckOutputs)("renders every slide and note of the deck %s", (file) => {
    const authored = new DOMParser().parseFromString(readFileSync(file, "utf8"), "text/html")
    const authoredSlides = Array.from(authored.querySelectorAll("main[data-deck] > section[data-slide]"))
    open(file, "active")
    expect(screen.queryByRole("alert")).toBeNull()
    const canvas = screen.getByTestId("output-page").shadowRoot!
    expect(authoredSlides).toHaveLength(6)
    expect(canvas.querySelectorAll("main[data-deck] > section[data-slide]")).toHaveLength(6)

    for (const slide of authoredSlides) {
      const number = slide.getAttribute("data-slide")!
      fireEvent.click(screen.getByRole("button", { name: `Slide ${number}` }))
      const shown = canvas.querySelector("section[data-deck-current]")!
      expect(shown.getAttribute("data-id")).toBe(slide.getAttribute("data-id"))
      for (const element of slide.querySelectorAll("[data-id]:not(aside)")) {
        const rendered = shown.querySelector(`[data-id="${element.getAttribute("data-id")}"]`)
        expect(rendered?.textContent, `${number}: ${element.getAttribute("data-id")}`).toBe(element.textContent)
      }
      const rows = (section: Element) => Array.from(section.querySelectorAll("tr"), (row) =>
        Array.from(row.querySelectorAll("th, td"), (cell) => cell.textContent))
      expect(rows(shown)).toEqual(rows(slide))

      const notes = slide.querySelector("aside[data-notes]")?.textContent ?? null
      const toggle = screen.queryByRole("button", { name: "Notes" })
      if (notes === null) {
        expect(toggle).toBeNull()
        continue
      }
      if (toggle!.getAttribute("aria-pressed") === "false") fireEvent.click(toggle!)
      // An empty notes element shows the Notes region with its label only.
      expect(screen.getByRole("region", { name: "Notes" })).toHaveTextContent(notes || /^Notes$/)
    }
    expect(authored.querySelectorAll("table td")).not.toHaveLength(0)
    expect(Array.from(authored.querySelectorAll("aside[data-notes]")).filter((notes) => notes.textContent?.trim())).toHaveLength(2)
  })

  it.each([...documentOutputs, ...fixtures])("renders read and Work views for %s", async (file) => {
    const readView = open(file, "active")
    await assertRendered(file)
    readView.unmount()

    open(file, "active", true)
    // document_v1 takes no writes (L697): an editable session opens it read-only.
    const retired = artifact(file, "active").format === "document_v1"
    expect(screen.getByRole("tab", { name: retired ? "Preview" : "Work" })).toHaveAttribute("data-active")
    if (retired) expect(screen.queryByRole("textbox")).toBeNull()
    await assertRendered(file)
  })
})
