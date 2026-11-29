// @vitest-environment jsdom
// Mirror-side parity cases outside the server corpus. Each expected answer is
// what apps/api's output_html validator returns for the same source.
import { readFileSync } from "node:fs"

import { describe, expect, it } from "vitest"

import { readDeck } from "@/components/candidate/cowork/deck-sanitize"
import { applyOutputOps } from "@/lib/aiw/output-html/operations"
import { readOutput } from "@/lib/aiw/output-html/sanitize"
import { appPath } from "@/__tests__/test-paths"

const HTML = '<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document">'
const HEAD = '<head><meta charset="utf-8"><title>T</title></head>'
const BODY = '<body><main data-doc><p data-id="p">ABC</p></main></body>'
const CANONICAL = `<!DOCTYPE html>\n<html lang="en" data-doc-version="1" data-profile="document">${HEAD}${BODY}</html>`
const spans = (count: number, text: string) => `${"<span>".repeat(count)}${text}${"</span>".repeat(count)}`

function expectServerAnswer(source: string, expected: string, markdown = "ABC") {
  const { output, rule } = readOutput(source)
  if (!expected.startsWith("<!DOCTYPE")) {
    expect(rule).toBe(expected)
    return
  }
  expect(rule).toBeNull()
  expect(output!.canonical).toBe(expected)
  expect(output!.markdown).toBe(markdown)
  expect(readOutput(expected).output?.canonical).toBe(expected)
}

describe("output mirror parity outside the corpus", () => {
  // libxml2 keeps the text and comments around head and body that the browser
  // drops or moves; a doctype adds nothing, and references decode first.
  it.each([
    ["a doctype after </html>", `${HTML}${HEAD}${BODY}</html><!DOCTYPE html>`, CANONICAL],
    ["a doctype after </body>", `${HTML}${HEAD}${BODY}<!DOCTYPE html></html>`, CANONICAL],
    ["a doctype in main", `${HTML}${HEAD}${BODY.replace("</p>", "</p><!DOCTYPE html>")}</html>`, CANONICAL],
    ["a doctype after <html>", `${HTML}<!DOCTYPE html>${HEAD}${BODY}</html>`, CANONICAL],
    ["a line feed reference after <html>", `${HTML}&#10;${HEAD}${BODY}</html>`, CANONICAL.replace(HEAD, `\n${HEAD}`)],
    ["a tab reference after the title", `${HTML}${HEAD.replace("</head>", "&Tab;</head>")}${BODY}</html>`, CANONICAL.replace("</head>", "\t</head>")],
    ["a space reference in head", `${HTML}${HEAD.replace("<title>", "&#32;<title>")}${BODY}</html>`, CANONICAL.replace("<title>", " <title>")],
    ["a line feed reference between head and body", `${HTML}${HEAD}&#10;${BODY}</html>`, CANONICAL.replace("<body>", "\n<body>")],
    ["a line feed reference after </body>", `${HTML}${HEAD}${BODY}&#x0A;</html>`, CANONICAL.replace("</body>", "</body>\n")],
    ["a line feed reference after </html>", `${HTML}${HEAD}${BODY}</html>&#10;`, CANONICAL],
    ["a no-break space after </body>", `${HTML}${HEAD}${BODY}&nbsp;</html>`, CANONICAL.replace("</body>", "</body> ")],
    ["a no-break space and a comment after </body>", `${HTML}${HEAD}${BODY}&nbsp;<!-- c --> </html>`, CANONICAL.replace("</body>", "</body> <!-- c --> ")],
    ["a bogus comment after <html>", `${HTML}<!x y>${HEAD}${BODY}</html>`, CANONICAL.replace(HEAD, `<!--x y-->${HEAD}`)],
    ["a bogus comment after </body>", `${HTML}${HEAD}${BODY}<!x y></html>`, CANONICAL.replace("</body>", "</body><!--x y-->")],
    ["short comments after </body>", `${HTML}${HEAD}${BODY}<!-->\n<!--->\n<!--a--!>\n</html>`, CANONICAL.replace("</body>", "</body><!---->\n<!---->\n<!--a-->\n")],
    ["references and a comment after </body> and </html>", `${HTML}${HEAD}${BODY} &#32; <!-- c -->\n</html>\n &#10;`, CANONICAL.replace("</body>", "</body>   <!-- c -->\n")],
    ["a no-break space reference after </html>", `${HTML}${HEAD}${BODY}</html>&nbsp;`, "document_siblings"],
    ["a no-break space after </html>", `${HTML}${HEAD}${BODY}</html> `, "document_siblings"],
    ["a no-break space after the title", `${HTML}${HEAD.replace("</head>", "&nbsp;</head>")}${BODY}</html>`, "html_input"],
    ["a no-break space after <html>", `${HTML}&nbsp;${HEAD}${BODY}</html>`, "html_input"],
  ])("gives the server's answer for %s", (_name, source, expected) => {
    expectServerAnswer(source, expected)
  })

  // libxml2 refuses the 257th open element, html and body included.
  it.each([
    ["252 nested spans", `${HTML}${HEAD}${BODY.replace("ABC", spans(252, "x"))}</html>`, CANONICAL.replace("ABC", spans(252, "x"))],
    ["253 nested spans", `${HTML}${HEAD}${BODY.replace("ABC", spans(253, "x"))}</html>`, "html_input"],
    ["253 nested spans without a body tag", `${HTML}${HEAD}${BODY.replace("ABC", spans(253, "x")).replace(/<\/?body>/g, "")}</html>`, "html_input"],
    ["a line break at the depth limit", `${HTML}${HEAD}${BODY.replace("ABC", spans(252, "<br>x"))}</html>`, "html_input"],
  ])("gives the server's answer for %s", (_name, source, expected) => {
    expectServerAnswer(source, expected, "x")
  })

  // An edit may reach depth 256, html counted as 1, so the stored file reads back.
  it.each([
    ["set_text in a paragraph", { kind: "set_text", id: "p", expected_text: "ABC" }, 252],
    ["insert_sibling after a list item", { kind: "insert_sibling", after_id: "l", id: "n" }, 251],
    ["insert_row in a table", { kind: "insert_row", after_id: "r", id: "n" }, 250],
  ])("applies the server's depth limit to %s", (_name, op, deepest) => {
    const base = `${HTML}${HEAD}${BODY.replace("</main>", '<ul><li data-id="l">a</li></ul><table><tr data-id="r"><td data-id="c">1</td></tr></table></main>')}</html>`
    const apply = (count: number) => applyOutputOps(base, [op.kind === "insert_row"
      ? { ...op, cells: [{ id: "nc", html: spans(count, "y") }] } : { ...op, html: spans(count, "y") }])
    const applied = apply(deepest)
    expect(applied.rule).toBeNull()
    expect(readOutput(applied.canonical!).rule).toBeNull()
    expect(apply(deepest + 1).rule).toBe("inline_markup")
  })

  it("refuses a moved element's own text with the moved element's rule", () => {
    expectServerAnswer(`${HTML}${HEAD}${BODY.replace('<p data-id="p">ABC</p>', '<table><div>A</div><tr data-id="r"><td data-id="c">1</td></tr></table>')}</html>`, "content_model")
  })

  // From the backend track: an attribute value holds at most 8,192 characters (code points).
  it.each([
    ["8,192 characters", "a".repeat(8192), null],
    ["8,192 characters as surrogate pairs", "\u{1F600}".repeat(8192), null],
    ["8,193 characters", "a".repeat(8193), "attribute_size"],
  ])("caps an attribute value at %s", (_name, value, rule) => {
    expect(readOutput(`${HTML}${HEAD}${BODY.replace('<p data-id="p">', `<p data-id="p" class="${value}">`)}</html>`).rule).toBe(rule)
  })

  it("checks every value's size before the element's other attribute rules", () => {
    const over = "a".repeat(8193)
    expectServerAnswer(`${HTML}${HEAD}${BODY.replace('<p data-id="p">', `<p data-id="p" onclick="x" class="${over}">`)}</html>`, "attribute_size")
    const figure = `<figure><svg aria-hidden="true"><path d="${"M0 0".repeat(2049)}"></path></svg><figcaption data-id="c">c</figcaption></figure>`
    expectServerAnswer(`${HTML}${HEAD}${BODY.replace('<p data-id="p">ABC</p>', figure)}</html>`, "attribute_size")
    // The batch applies; the check of the stored bytes refuses it.
    const ops = [{ kind: "set_text", id: "p", expected_text: "ABC", html: `<span class="${over}">y</span>` }]
    expect(applyOutputOps(`${HTML}${HEAD}${BODY}</html>`, ops).rule).toBe("attribute_size")
  })
})

// Each runs in milliseconds; a pass that is quadratic in its input takes seconds.
const BUDGET_MS = 1000

function timed<T>(run: () => T): T {
  const start = performance.now()
  const result = run()
  expect(performance.now() - start).toBeLessThan(BUDGET_MS)
  return result
}

describe("linear time on repeated constructs", () => {
  const withClass = (value: string) => `${HTML}${HEAD}${BODY.replace('<p data-id="p">', `<p data-id="p" class="${value}">`)}</html>`
  const withStyle = (css: string) => `${HTML}${HEAD.replace("</head>", `<style>${css}</style></head>`)}${BODY}</html>`

  it.each([
    ["unclosed &{", "&{", "&amp;{", 2],
    ["unclosed <!--", "&lt;!--", "&lt;!--", 4],
  ])("escapes %s in an attribute value", (_name, written, escaped, length) => {
    const output = readOutput(withClass(written.repeat(8192 / length))).output!
    expect(output.canonical).toContain(`class="${escaped.repeat(8192 / length)}"`)
    expect(timed(() => readOutput(withClass(written.repeat(131072 / length)))).rule).toBe("attribute_size")
    // The deck has no cap: its writer escapes 128 KiB before the 32 KB guard refuses the file.
    const deck = readFileSync(appPath("../api/app/resources/deck_template.html"), "utf8").replace("<h1 ", `<h1 class="${written.repeat(131072 / length)}" `)
    expect(timed(() => readDeck(deck)).rule).toBe("file_size")
  })

  it.each([
    ["without table text", ""],
    ["and 1,000 table text runs", `<table><tr data-id="r"><td data-id="c">1</td></tr>${"&nbsp;<!--c-->".repeat(1000)}</table>`],
  ])("holds table text beside 600,000 hyphens after table-text %s", (_name, table) => {
    const body = `<p data-id="t">table-text${"-".repeat(600_000)}</p>${table}`
    const output = timed(() => readOutput(`${HTML}${HEAD}${BODY.replace('<p data-id="p">ABC</p>', body)}</html>`).output!)
    expect(output.canonical).toBe(CANONICAL.replace('<p data-id="p">ABC</p>', body.replaceAll("&nbsp;", "\u00a0")))
    expect(output.markdown).toBe(`table-text${"-".repeat(600_000)}${table ? "\n\n| 1 |\n| --- |" : ""}`)
  })

  it("moves 131,072 elements out of an unclosed heading", () => {
    const hrs = "<hr>".repeat(131072)
    // Moving them in one variadic call overflowed the argument limit.
    const output = readOutput(`${HTML}${HEAD}${BODY.replace('<p data-id="p">ABC</p>', `<h2 data-id="h">T<p data-id="p">x</p>${hrs}`)}</html>`).output!
    expect(output.canonical).toBe(CANONICAL.replace('<p data-id="p">ABC</p>', `<h2 data-id="h">T</h2><p data-id="p">x</p>${hrs}`))
    expect(output.markdown).toBe("## T\n\nx")
  })

  it.each([
    ["!", `p{x:${" !".repeat(65536)}}`, "css_declaration"],
    ["var()", `p{color:${"var(--doc-fg) ".repeat(65536)}}`, null],
    ["nested calls", `p{background:${"linear-gradient(".repeat(8192)}${")".repeat(8192)}}`, null],
    ["a long name in an outline", `p{outline:${"a".repeat(131072)}}`, null],
    ["a long name in a shadow", `p{box-shadow:${"a".repeat(131072)}}`, "css_overlay"],
  ])("checks a stylesheet with repeated %s", (_name, css, rule) => {
    expect(timed(() => readOutput(withStyle(css))).rule).toBe(rule)
  })
})
