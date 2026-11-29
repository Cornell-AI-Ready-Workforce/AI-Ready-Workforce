import { describe, expect, it } from "vitest"

import { chartValue, drawChart, readChart } from "@/components/candidate/cowork/formats/output/output-charts"
import { readOutputDocument } from "@/components/candidate/cowork/formats/output/output-document"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"
import {
  beginEdit,
  canDeleteRow,
  createOutputDraft,
  deleteRow,
  deleteSibling,
  insertRowAfter,
  insertSiblingAfter,
  isOutputDirty,
  outputElement,
  outputOps,
  type OutputDraft,
  recordUndo,
  redoOutput,
  resetOutputDraft,
  undoOutput,
  validateOutputDraft,
} from "@/components/candidate/cowork/formats/output/output-editor"
import { rebaseOutputDraft } from "@/components/candidate/cowork/formats/output/output-rebase"
import { outputTextLines } from "@/components/candidate/cowork/formats/output/output-text-lines"
import { normalizeEditable } from "@/components/candidate/cowork/inline-edit"

function file(main: string, profile = "document"): string {
  return `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="${profile}"><head><meta charset="utf-8"><title>Memo</title><style>:root{font-family:Georgia,serif}p{margin:0}</style></head><body>${main}</body></html>`
}

const MEMO = file([
  "<main data-doc>",
  '<h1 data-id="title">Q3 memo</h1>',
  '<p data-id="p1">West is <strong>under</strong> plan.</p>',
  '<ul><li data-id="b1">First</li><li data-id="b2">Second</li></ul>',
  '<figure data-chart="bar"><figcaption data-id="cap">Revenue</figcaption><table>',
  '<thead><tr data-id="h"><th data-id="h1">Region</th><th data-id="h2">Revenue ($M)</th></tr></thead>',
  '<tbody><tr data-id="r1"><td data-id="r1c1">West</td><td data-id="r1c2">1.42</td></tr>',
  '<tr data-id="r2"><td data-id="r2c1">East</td><td data-id="r2c2">$1,250</td></tr></tbody>',
  "</table></figure>",
  "</main>",
].join(""))

function draftOf(html = MEMO): OutputDraft {
  const read = readOutputDocument(html)
  if (!read.document) throw new Error(read.rule)
  return createOutputDraft(read.document, html)
}

function element(draft: OutputDraft, id: string): Element {
  return outputElement(draft, id)!
}

describe("output_html_v1 documents", () => {
  it("maps :root to the wrapper and refuses a root without a profile", () => {
    expect(readOutputDocument(MEMO).document?.css).toContain("[data-output-root]{font-family:Georgia,serif}")
    expect(readOutputDocument(MEMO.replace(' data-profile="document"', "")).rule).toBe("doc_profile")
  })

  it("refuses what must never reach the live page", () => {
    expect(readOutputDocument(MEMO.replace("</main>", '<p data-id="x" onclick="alert(1)">x</p></main>')).rule).toBe("event_attribute")
    expect(readOutputDocument(MEMO.replace("</main>", "<script>alert(1)</script></main>")).rule).toBe("forbidden_element")
  })
})

describe("output_transaction_v1 ops from the draft", () => {
  it("is clean until an element changes, then sends set_text with the saved text as expected_text", () => {
    const draft = draftOf()
    expect(isOutputDirty(draft)).toBe(false)
    element(draft, "p1").innerHTML = "West is <em>under</em> plan, by 6%."
    draft.version += 1
    expect(outputOps(draft)).toEqual([
      { kind: "set_text", id: "p1", expected_text: "West is under plan.", html: "West is <em>under</em> plan, by 6%." },
    ])
  })

  it("adds and deletes list items and body rows as sibling and row ops", () => {
    const draft = draftOf()
    const added = insertSiblingAfter(draft, element(draft, "b2"), null)!
    added.textContent = "Third"
    deleteSibling(draft, element(draft, "b1"))
    const row = insertRowAfter(draft, element(draft, "r2"))
    row.children[0].textContent = "North"
    row.children[1].textContent = "0.9"
    deleteRow(draft, element(draft, "r1"))
    expect(outputOps(draft)).toEqual([
      { kind: "insert_sibling", after_id: "b2", id: "n1", html: "Third" },
      { kind: "insert_row", after_id: "r2", id: "n2", cells: [{ id: "n3", html: "North" }, { id: "n4", html: "0.9" }] },
      { kind: "delete_element", id: "b1" },
      { kind: "delete_row", id: "r1" },
    ])
  })

  it("keeps the last list item and the last body row", () => {
    const draft = draftOf()
    deleteSibling(draft, element(draft, "b1"))
    expect(deleteSibling(draft, element(draft, "b2"))).toBeNull()
    deleteRow(draft, element(draft, "r1"))
    deleteRow(draft, element(draft, "r2"))
    expect(outputElement(draft, "b2")).not.toBeNull()
    expect(outputElement(draft, "r2")).not.toBeNull()
  })

  it("leaves the app's chart and editing marks out of the ops, which the validator mirror applies", () => {
    const draft = draftOf()
    drawChart(draft.main.querySelector("figure")!)
    element(draft, "p1").setAttribute("contenteditable", "true")
    element(draft, "p1").textContent = "West is under plan, by 6%."
    draft.version += 1
    expect(validateOutputDraft(draft)).toBeNull()
    const saved = applyOutputOps(draft.document.canonical, outputOps(draft)).canonical!
    expect(saved).toContain("West is under plan, by 6%.")
    expect(saved).not.toContain("data-aiw-render")
    expect(saved).not.toContain("contenteditable")
  })

  it("refuses before sending what the server would refuse, by its first rule", () => {
    const draft = draftOf()
    element(draft, "r2c2").textContent = "1.2M"
    draft.version += 1
    expect(validateOutputDraft(draft)).toBe("chart_value")
  })

  it("Cancel goes back to the saved file", () => {
    const draft = draftOf()
    element(draft, "p1").textContent = "Changed"
    draft.version += 1
    resetOutputDraft(draft)
    expect(isOutputDirty(draft)).toBe(false)
  })

  it("Return to editor replays the draft's changes on the newer file", () => {
    const draft = draftOf()
    element(draft, "p1").textContent = "Mine"
    draft.version += 1
    const newer = MEMO.replace("Q3 memo", "Q3 memo (final)")
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    expect(element(rebased.draft, "title").textContent).toBe("Q3 memo (final)")
    expect(outputOps(rebased.draft)).toEqual([{ kind: "set_text", id: "p1", expected_text: "West is under plan.", html: "Mine" }])
    expect(rebased.unresolved).toEqual([])
  })

  it("Return to editor keeps a change with no place in the newer file as unresolved, and renames a taken id", () => {
    const draft = draftOf()
    element(draft, "p1").textContent = "Mine"
    insertSiblingAfter(draft, element(draft, "b1"), null)!.textContent = "Mine too"
    insertSiblingAfter(draft, element(draft, "b2"), null)!.textContent = "Last"
    // The newer file drops p1 and b1, and takes the id n2 for a heading.
    const newer = MEMO.replace('<p data-id="p1">West is <strong>under</strong> plan.</p>', '<h2 data-id="n2">Added</h2>')
      .replace('<li data-id="b1">First</li>', "")
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    expect(rebased.unresolved.map(({ id, mine, latest }) => ({ id, mine, latest }))).toEqual([
      { id: "p1", mine: "Mine", latest: null },
      { id: "n1", mine: "Mine too", latest: null },
    ])
    expect(outputOps(rebased.draft)).toEqual([{ kind: "insert_sibling", after_id: "b2", id: "n3", html: "Last" }])
  })

  it("Return to editor leaves out a change the newer element no longer takes, so the save builds what the draft shows", () => {
    const draft = draftOf()
    deleteSibling(draft, element(draft, "p1"))
    insertRowAfter(draft, element(draft, "r1")).firstElementChild!.textContent = "North"
    element(draft, "cap").textContent = "Revenue by region"
    // The Assistant made p1 a heading and gave the chart a third column.
    const newer = MEMO.replace('<p data-id="p1">West is <strong>under</strong> plan.</p>', '<h2 data-id="p1">West is under plan</h2>')
      .replace("Revenue ($M)</th>", 'Revenue ($M)</th><th data-id="h3">Plan</th>')
      .replace("1.42</td>", '1.42</td><td data-id="r1c3">1.5</td>')
      .replace("$1,250</td>", '$1,250</td><td data-id="r2c3">1.2</td>')
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    expect(rebased.unresolved.map(({ id, mine, latest }) => ({ id, mine, latest }))).toEqual([
      { id: "n1", mine: "North", latest: null },
      { id: "p1", mine: null, latest: "West is under plan" },
    ])
    const saved = applyOutputOps(newer, outputOps(rebased.draft))
    expect(saved.rule).toBeNull()
    const shape = (main: Element) => Array.from(main.querySelectorAll("[data-id]"), (node) => `${node.localName}#${node.getAttribute("data-id")} ${node.textContent}`)
    expect(shape(readOutputDocument(saved.canonical!).document!.body.querySelector("main")!)).toEqual(shape(rebased.draft.main))
    expect(element(rebased.draft, "cap").textContent).toBe("Revenue by region")
  })

  it("Return to editor replays a font change without replacing the newer text", () => {
    const draft = draftOf()
    ;(element(draft, "p1") as HTMLElement).style.fontSize = "18px"
    draft.version += 1
    expect(outputOps(draft)).toEqual([{ kind: "set_font", id: "p1", size: 18 }])
    const newer = MEMO.replace("West is <strong>under</strong> plan.", "West recovered.")
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    expect(element(rebased.draft, "p1").textContent).toBe("West recovered.")
    expect(outputOps(rebased.draft)).toEqual([{ kind: "set_font", id: "p1", size: 18 }])
    expect(rebased.parallel.map((edit) => edit.id)).toEqual(["p1"])
  })

  it("Return to editor gives an inserted row and its cells distinct free ids when the newer file took theirs", () => {
    const draft = draftOf()
    const row = insertRowAfter(draft, element(draft, "r2"))
    row.children[0].textContent = "North"
    row.children[1].textContent = "0.9"
    // The newer file took n1, n2 and n3 for its own row.
    const newer = MEMO.replace("</tr></tbody>", '</tr><tr data-id="n1"><td data-id="n2">South</td><td data-id="n3">1.1</td></tr></tbody>')
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    const [op] = outputOps(rebased.draft)
    expect(op).toEqual({ kind: "insert_row", after_id: "r2", id: "n4", cells: [{ id: "n5", html: "North" }, { id: "n6", html: "0.9" }] })
    expect(validateOutputDraft(rebased.draft)).toBeNull()
  })

  it("Return to editor leaves no editing marks on an inserted row whose cell was being edited", () => {
    const draft = draftOf()
    const row = insertRowAfter(draft, element(draft, "r2"))
    beginEdit(draft, row.children[0])
    const newer = MEMO.replace("Q3 memo", "Q3 memo (final)")
    const rebased = rebaseOutputDraft(draft, readOutputDocument(newer).document!, newer)
    expect(rebased.draft.main.querySelector("[contenteditable], [spellcheck]")).toBeNull()
  })

  it("counts the last row per tbody, as the server does, when deleting and when replaying a delete", () => {
    const table = (bodies: string) => file(`<main data-doc><table><thead><tr data-id="h"><th data-id="h1">Region</th></tr></thead>${bodies}</table></main>`)
    const one = table('<tbody><tr data-id="r1"><td data-id="c1">West</td></tr><tr data-id="r2"><td data-id="c2">East</td></tr></tbody>')
    const two = table('<tbody><tr data-id="r1"><td data-id="c1">West</td></tr></tbody><tbody><tr data-id="r2"><td data-id="c2">East</td></tr></tbody>')
    const draft = draftOf(two)
    expect(canDeleteRow(element(draft, "r1"))).toBe(false)
    deleteRow(draft, element(draft, "r1"))
    expect(outputElement(draft, "r1")).not.toBeNull()
    // A delete that was valid in one tbody is unresolved once the newer file splits the body.
    const mine = draftOf(one)
    deleteRow(mine, element(mine, "r1"))
    expect(outputOps(mine)).toEqual([{ kind: "delete_row", id: "r1" }])
    const rebased = rebaseOutputDraft(mine, readOutputDocument(two).document!, two)
    expect(rebased.unresolved.map(({ id }) => id)).toEqual(["r1"])
    expect(outputOps(rebased.draft)).toEqual([])
  })

  it("places an item whose anchor is deleted later after that anchor, so the deletes leave the order", () => {
    const draft = draftOf()
    insertSiblingAfter(draft, element(draft, "b1"), null)!.textContent = "Between"
    deleteSibling(draft, element(draft, "b1"))
    expect(outputOps(draft)).toEqual([
      { kind: "insert_sibling", after_id: "b1", id: "n1", html: "Between" },
      { kind: "delete_element", id: "b1" },
    ])
  })

  it("Enter over a selection deletes the selection before it splits", () => {
    const draft = draftOf()
    const text = element(draft, "p1").firstChild as Text
    const range = document.createRange()
    range.setStart(text, 3)
    range.setEnd(text, 7)
    insertSiblingAfter(draft, element(draft, "p1"), range)
    expect(element(draft, "p1").innerHTML).toBe("Wes")
    expect(element(draft, "n1").innerHTML).toBe(" <strong>under</strong> plan.")
  })

  it("keeps the file's own style and class on a mark, and drops what typing adds", () => {
    const styled = MEMO.replace("<strong>under</strong>", '<strong class="flag" style="color:var(--doc-accent)">under</strong>')
    const draft = draftOf(styled)
    const paragraph = element(draft, "p1")
    paragraph.insertAdjacentHTML("beforeend", '<span style="font-size: 15px">!</span><b class="flag">?</b>')
    normalizeEditable(paragraph, draft.marks)
    draft.version += 1
    expect(outputOps(draft)).toEqual([{
      kind: "set_text",
      id: "p1",
      expected_text: "West is under plan.",
      html: 'West is <strong style="color:var(--doc-accent)" class="flag">under</strong> plan.!?',
    }])
  })

  it("adds a row with one cell per column of the widest row", () => {
    const ragged = '<table><thead><tr data-id="ph"><th data-id="pa">A</th><th data-id="pb">B</th><th data-id="pc">C</th></tr></thead><tbody><tr data-id="pr"><td data-id="pr1">1</td><td data-id="pr2">2</td></tr></tbody></table>'
    const draft = draftOf(MEMO.replace("</main>", `${ragged}</main>`))
    const row = insertRowAfter(draft, element(draft, "pr"))
    expect(Array.from(row.children, (cell) => cell.localName)).toEqual(["td", "td", "td"])
    draft.version += 1
    expect(validateOutputDraft(draft)).toBeNull()
  })

  it("undoes and redoes typing, Enter and a new row as steps, with the insertions they made", () => {
    const draft = draftOf()
    recordUndo(draft, "type:p1")
    element(draft, "p1").textContent = "Typed"
    recordUndo(draft, "type:p1")
    element(draft, "p1").textContent = "Typed more"
    recordUndo(draft)
    insertSiblingAfter(draft, element(draft, "b2"), null)
    recordUndo(draft)
    insertRowAfter(draft, element(draft, "r2"))
    draft.version += 1
    const ops = () => outputOps(draft).map((op) => op.kind)
    expect(ops()).toEqual(["set_text", "insert_sibling", "insert_row"])
    undoOutput(draft)
    expect(ops()).toEqual(["set_text", "insert_sibling"])
    undoOutput(draft)
    expect(ops()).toEqual(["set_text"])
    undoOutput(draft)
    expect(isOutputDirty(draft)).toBe(false)
    expect(undoOutput(draft)).toBe(false)
    redoOutput(draft)
    redoOutput(draft)
    expect(ops()).toEqual(["set_text", "insert_sibling"])
    expect(element(draft, "p1").textContent).toBe("Typed more")
  })
})

describe("output History lines", () => {
  it("walks contract-shaped projection nodes: lists, tables, charts and slides", () => {
    const text = {
      version: "output_text_v1",
      profile: "deck",
      title: "Q3 review",
      body: [{
        kind: "slide",
        number: 1,
        id: "s1",
        layout: "chart",
        body: [
          { kind: "heading", id: "h", level: 2, text: "Revenue" },
          { kind: "list", ordered: false, items: [{ id: "b1", text: "West under plan" }] },
          {
            kind: "chart",
            chart: "bar",
            caption: "By region",
            table: { kind: "table", rows: [{ id: "r1", group: "tbody", cells: [{ id: "c1", text: "West" }, { id: "c2", text: "1.42" }] }] },
          },
        ],
        notes: "Point to West.",
      }],
    }
    expect(outputTextLines(text)).toEqual(["Q3 review", "Revenue", "West under plan", "By region", "West | 1.42", "Point to West."])
  })
})

describe("app-drawn charts", () => {
  it("draws extreme values without a RangeError, with bounded tick labels", () => {
    const tiny = `0.${"0".repeat(120)}1`
    const draft = draftOf(MEMO.replace("1.42", tiny).replace("$1,250", `1${"0".repeat(400)}`))
    const figure = draft.main.querySelector("figure")!
    expect(() => drawChart(figure)).not.toThrow()
    const ticks = Array.from(figure.querySelectorAll(".aiw-chart-tick"), (tick) => tick.textContent ?? "")
    expect(ticks.length).toBeGreaterThan(0)
    expect(Math.max(...ticks.map((tick) => tick.length))).toBeLessThanOrEqual(10)
  })

  it.each([
    ["10", "4", ["0", "2.5", "5", "7.5", "10"]],
    ["1", "0.4", ["0", "0.25", "0.5", "0.75", "1"]],
    ["0.1", "0.04", ["0", "0.025", "0.05", "0.075", "0.1"]],
    ["0.000001", "0.0000004", ["0", "2.5e-7", "5e-7", "7.5e-7", "1e-6"]],
    ["0.0000001", "0.00000004", ["0", "2.5e-8", "5e-8", "7.5e-8", "1e-7"]],
  ])("labels the ticks up to a maximum of %s with the step's own decimals", (high, other, labels) => {
    const draft = draftOf(MEMO.replace(">1.42<", `>${high}<`).replace("$1,250", other))
    const figure = draft.main.querySelector("figure")!
    drawChart(figure)
    expect(Array.from(figure.querySelectorAll(".aiw-chart-tick"), (tick) => tick.textContent)).toEqual(labels)
  })

  it("reads values with currency, separators and percent, and an empty cell as a gap", () => {
    expect(["1.42", "$1,250", "-3%", "", "n/a"].map(chartValue)).toEqual([1.42, 1250, -3, null, null])
  })

  it("draws one shape per value with the series class, and again when a cell changes", () => {
    const draft = draftOf()
    const figure = draft.main.querySelector("figure")!
    expect(readChart(figure)?.series).toEqual([{ name: "Revenue ($M)", values: [1.42, 1250], raw: ["1.42", "$1,250"] }])
    drawChart(figure)
    const bars = () => figure.querySelectorAll("[data-chart-render] rect.aiw-chart-fill-1")
    expect(bars()).toHaveLength(2)
    element(draft, "r2c2").textContent = ""
    drawChart(figure)
    expect(bars()).toHaveLength(1)
    expect(figure.querySelectorAll("[data-chart-render]")).toHaveLength(1)
  })
})
