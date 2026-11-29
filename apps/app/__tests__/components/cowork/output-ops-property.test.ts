import { describe, expect, it } from "vitest"

import { readOutputDocument } from "@/components/candidate/cowork/formats/output/output-document"
import {
  bodyRowOf,
  canAddSibling,
  canDeleteRow,
  canDeleteSibling,
  createOutputDraft,
  deleteRow,
  deleteSibling,
  insertRowAfter,
  insertSiblingAfter,
  outputOps,
  type OutputDraft,
  type OutputOp,
  recordUndo,
  undoOutput,
  validateOutputDraft,
} from "@/components/candidate/cowork/formats/output/output-editor"

const PLACED = "p[data-id],li[data-id],blockquote[data-id],tr[data-id]"

const BASE = `<!DOCTYPE html>
<html lang="en" data-doc-version="1" data-profile="document"><head><meta charset="utf-8"><title>Memo</title><style>p{margin:0}</style></head>
<body><main data-doc>
<h1 data-id="t">Memo</h1><p data-id="p1">One</p><p data-id="p2">Two</p>
<ul><li data-id="a">A</li><li data-id="b">B</li><li data-id="c">C</li></ul>
<blockquote data-id="q">Quote</blockquote>
<section><h2 data-id="s">Part</h2><p data-id="p3">Three</p></section>
<table><thead><tr data-id="h"><th data-id="h1">K</th><th data-id="h2">V</th></tr></thead>
<tbody><tr data-id="r1"><td data-id="r1a">x</td><td data-id="r1b">1</td></tr><tr data-id="r2"><td data-id="r2a">y</td><td data-id="r2b">2</td></tr></tbody></table>
</main></body></html>`

// A small stand-in for the server's apply_ops (apps/api/app/core/output_html_operations.py):
// in order, each insert directly after its target with the target's tag; a missing target fails.
function applyOps(saved: Element, ops: OutputOp[]): Element {
  const main = saved.cloneNode(true) as Element
  const find = (id: string) => {
    const found = main.querySelector(`[data-id="${id}"]`)
    if (!found) throw new Error(`unknown_element ${id}`)
    return found
  }
  for (const op of ops) {
    if (op.kind === "set_text") find(op.id).innerHTML = op.html
    else if (op.kind === "insert_sibling") {
      const target = find(op.after_id)
      const added = main.ownerDocument.createElement(target.localName)
      added.setAttribute("data-id", op.id)
      added.innerHTML = op.html
      target.after(added)
    } else if (op.kind === "insert_row") {
      const target = find(op.after_id)
      const row = main.ownerDocument.createElement("tr")
      row.setAttribute("data-id", op.id)
      op.cells.forEach((cell, index) => {
        const added = main.ownerDocument.createElement(target.children[index]?.localName ?? "td")
        added.setAttribute("data-id", cell.id)
        added.innerHTML = cell.html
        row.append(added)
      })
      target.after(row)
    } else if (op.kind === "delete_element" || op.kind === "delete_row") find(op.id).remove()
  }
  return main
}

function shape(main: Element): string[] {
  return Array.from(main.querySelectorAll(PLACED), (element) => `${element.localName}#${element.getAttribute("data-id")}:${element.textContent}`)
}

// mulberry32: a seeded generator, so a failing sequence can be replayed by its seed.
function random(seed: number): () => number {
  let state = seed
  return () => {
    state = (state + 0x6d2b79f5) | 0
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state)
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296
  }
}

function step(draft: OutputDraft, next: () => number, label: number): void {
  const pick = <T,>(items: T[]): T | undefined => items[Math.floor(next() * items.length)]
  const placed = Array.from(draft.main.querySelectorAll(PLACED))
  const action = Math.floor(next() * 6)
  if (action === 5) {
    undoOutput(draft)
    return
  }
  recordUndo(draft)
  if (action === 0) {
    const target = pick(placed.filter(canAddSibling))
    if (target) insertSiblingAfter(draft, target, null)!.textContent = `new ${label}`
  } else if (action === 1) {
    const target = pick(placed.filter(canDeleteSibling))
    if (target) deleteSibling(draft, target)
  } else if (action === 2) {
    const row = pick(placed.filter((element) => element.localName === "tr" && bodyRowOf(element.firstElementChild!)))
    if (row) insertRowAfter(draft, row).firstElementChild!.textContent = `row ${label}`
  } else if (action === 3) {
    const row = pick(placed.filter((element) => element.localName === "tr" && bodyRowOf(element.firstElementChild!) && canDeleteRow(element)))
    if (row) deleteRow(draft, row)
  } else {
    const target = pick(placed.filter((element) => element.localName !== "tr"))
    if (target) target.textContent = `edit ${label}`
  }
  draft.version += 1
}

describe("output_transaction_v1 ops for random edit sequences", () => {
  it("rebuild the draft's elements, in the draft's order, when applied to the saved file", () => {
    const document = readOutputDocument(BASE).document!
    for (let seed = 1; seed <= 300; seed += 1) {
      const draft = createOutputDraft(document, BASE)
      const next = random(seed)
      const steps = 4 + Math.floor(next() * 10)
      for (let index = 0; index < steps; index += 1) step(draft, next, index)
      expect(validateOutputDraft(draft), `seed ${seed}`).toBeNull()
      expect(shape(applyOps(draft.savedMain, outputOps(draft))), `seed ${seed}`).toEqual(shape(draft.main))
    }
    // 300 drafts through the validator mirror: about 2 s alone, more on a loaded runner.
  }, 20_000)
})
