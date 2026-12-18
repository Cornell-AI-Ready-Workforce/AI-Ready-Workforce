// The document profile (L601; owner pick: mock-up variant A): the platform's one
// stylesheet for a document, policy, record or plan. It draws a source frame
// whose html has data-profile="document", an output's main[data-doc] in its
// shadow root, and a read-only document_v1 document view under its profile root
// (data-aiw-profile). The file supplies content only: h1 title, an optional
// p[data-meta] line directly after it, then flow content. Every value is a
// document token, so a scenario look reaches the accents and its font family
// (--doc-font). The scope is :where(), so a stored output's own CSS (its
// template look, set_font, Assistant rules) wins over this base layer.
// The [data-block] alternates drew the retired document_v1 editor's rows
// (L697). They stay: inside :is() they set the specificity of the rules that
// hold them, and every Output and Source draws from these rules.

// mount.ts's OUTPUT_ROOT_ATTRIBUTE, written out: the source frame's modules load
// under plain Node (scripts/source-check-modules.mjs), and mount.ts imports
// TypeScript that Node cannot strip. document-profile.test.tsx checks they match.
const OUTPUT_ROOT_ATTRIBUTE = "data-output-root"

const ROOT = ':where([data-profile="document"],[data-aiw-profile="document"])'
const OUTPUT = `[${OUTPUT_ROOT_ATTRIBUTE}][data-profile="document"]`
// The page: a source's body, an output's main, the app's profile root.
const PAGE = `:where(html[data-profile="document"]:not([${OUTPUT_ROOT_ATTRIBUTE}]) > body,${OUTPUT} main[data-doc],[data-aiw-profile="document"])`
// A flow container whose children take the block rhythm. A source's blocks may
// sit in a main (the converter's source_document() writes body > main).
const FLOW = `:where(${PAGE},html[data-profile="document"]:not([${OUTPUT_ROOT_ATTRIBUTE}]) > body > main,${ROOT} section)`
const FONT = "var(--doc-font,var(--font-sans,system-ui,sans-serif))"
// The two scroll boxes of a page (L628): a source frame's document and an
// output's host. A WebKit or Blink scroll bar style keeps the bar drawn, where
// a macOS overlay bar shows only while the page scrolls. The style holds both
// bars of a box, so it applies only while the box carries data-wide: its page
// is wider than the pane (the frame's bridge script and OutputPage measure it).
// A page that fits keeps the browser's own bars.
const PAGE_BOXES = [`html[data-profile="document"][data-wide]:not([${OUTPUT_ROOT_ATTRIBUTE}])`, ":host([data-wide])"]
// A table in a source frame's document: its own sideways scroll box.
const SOURCE_TABLE = `:where(html[data-profile="document"]:not([${OUTPUT_ROOT_ATTRIBUTE}])) table`
const bar = (boxes: string[], part: string, body: string) =>
  `${boxes.map((box) => `${box}::-webkit-scrollbar${part}`).join(",")}{${body}}`
// The drawn bar: thin and in the document tokens.
const BAR_RULES = [
  ["", "width:8px;height:8px"],
  ["-thumb", "border-radius:4px;background:color-mix(in srgb,var(--doc-muted) 55%,var(--doc-bg))"],
  ["-thumb:hover", "background:var(--doc-muted)"],
  ["-track", "background:transparent"],
  ["-corner", "background:transparent"],
]

const is = (tag: string, block = tag) => `:is(${tag},[data-block="${block}"])`
const TITLE = `:is(h1:not([data-org]),h2[data-title],[data-block="h1"],[data-block="title"])`
const ORG = is("h1[data-org]", "org")
const META = is("p[data-meta]", "meta")
const SUBHEAD = `:is(${is("h3")},${is("h4")},${is("h5")},${is("h6")})`
// The title block: a title that opens the page or follows its org line or logo.
const HEAD = `:is(${TITLE}:first-child,:is(${ORG},header) + ${TITLE})`
// The header's last line: the meta line, or a title without one.
const HEADER_END = `:is(${HEAD} + ${META},${HEAD}:not(:has(+ ${META})))`

export const DOCUMENT_CSS = [
  `${PAGE}{display:block;margin:0;padding:36px 48px 44px;background:var(--doc-bg);color:var(--doc-fg);font-family:${FONT};font-size:15px;line-height:1.6}`,
  `${ROOT} :where(h1,h2,h3,h4,h5,h6,p,ul,ol,li,blockquote,table,figure,hr,header,footer,section){margin:0}`,
  `${FLOW} > * + *{margin-top:10px}`,
  `${FLOW} > * + ${is("h2")}{margin-top:22px}`,
  `${FLOW} > * + ${SUBHEAD}{margin-top:16px}`,
  // Header: an org line (the document_v1 view marks it), the title, the meta line.
  `${ROOT} ${ORG}{font-size:12px;font-weight:500;line-height:1.5;letter-spacing:.06em;color:var(--doc-muted)}`,
  `${ROOT} ${TITLE}{font-size:25px;font-weight:450;line-height:1.15;letter-spacing:-.25px;color:var(--doc-fg)}`,
  `${FLOW} > ${HEAD} + ${META}{margin-top:8px}`,
  `${ROOT} ${META}{font-size:13px;line-height:1.5;color:var(--doc-muted)}`,
  `${FLOW} > ${HEADER_END}{padding-bottom:16px;border-bottom:1px solid var(--doc-rule)}`,
  `${FLOW} > ${HEADER_END} + *{margin-top:24px}`,
  `${ROOT} ${is("h2:not([data-title])", "h2")}{font-size:20px;font-weight:450;line-height:1.3}`,
  `${ROOT} ${SUBHEAD}{font-size:18px;font-weight:450;line-height:1.35}`,
  // One measure for the whole column, about 68 characters of the 15 px body.
  // A ch measure follows each block's own font, so a bold header bar and the
  // rows under it (an output's p.cols and ul.rows) would differ in width. The
  // title and its rule (a title without a meta line draws it) keep the column.
  `${ROOT} :is(p,ul,ol,blockquote,h1,h2,h3,h4,h5,h6,[data-block]){box-sizing:border-box;max-width:40rem}`,
  `${ROOT} :is(ul,ol){padding-left:22px}`,
  `${ROOT} ul{list-style:disc}`,
  `${ROOT} ol{list-style:decimal}`,
  `${ROOT} li + li,${FLOW} > [data-block="li"] + [data-block="li"]{margin-top:4px}`,
  `${ROOT} :is(strong,b){font-weight:600}`,
  `${ROOT} a{color:var(--doc-accent)}`,
  `${ROOT} blockquote{padding:10px 14px;border-radius:6px;background:var(--doc-surface)}`,
  `${ROOT} hr{border:0;border-top:1px solid var(--doc-rule)}`,
  // Tables: the spreadsheet profile's header row and grid (owner pick M1).
  `${ROOT} table{border-collapse:separate;border-spacing:0;border-top:1px solid var(--doc-rule);border-left:1px solid var(--doc-rule);font-size:13.5px;line-height:1.45;font-variant-numeric:tabular-nums}`,
  // A cell keeps its words whole (L626). In an Output, a table wider than the
  // pane scrolls its page sideways.
  `${ROOT} :is(th,td){padding:6px 10px;border-right:1px solid var(--doc-rule);border-bottom:1px solid var(--doc-rule);text-align:left;vertical-align:top;overflow-wrap:break-word}`,
  `${ROOT} th{background:var(--doc-bg);font-weight:600;box-shadow:inset 0 -2px 0 var(--doc-rule)}`,
  // A numeric cell wraps at its spaces and keeps each number whole, so a header
  // or a term in a fixed-width column ("Price / person") does not clip.
  `${ROOT} [data-numeric]{text-align:right;overflow-wrap:normal}`,
  // In a source, a table wider than the frame scrolls sideways in its own box,
  // so the text around it stays in place; a table that fits keeps its width.
  // As a block the table is the scroll box, and the browser draws its rows in
  // an anonymous table inside it. The table's top and left borders stay on the
  // box, and the columns slide under them while the table scrolls.
  `${SOURCE_TABLE}{display:block;width:fit-content;max-width:100%;overflow-x:auto}`,
  // In the app's table region the region draws the outer edge.
  `${ROOT} .workspace-table-scroll{border-color:var(--doc-rule);border-radius:6px}`,
  `${ROOT} .workspace-table-scroll table{border:0}`,
  `${ROOT} .workspace-table-scroll :is(th,td):last-child{border-right:0}`,
  `${ROOT} .workspace-table-scroll tbody tr:last-child td{border-bottom:0}`,
  `${ROOT} .workspace-table-scroll th{position:sticky;top:0;z-index:2}`,
  // Outputs: the logo line, figures and charts, the footer.
  `${ROOT} main[data-doc] > header{display:flex;flex-direction:column;gap:6px}`,
  `${ROOT} main[data-doc] > header figure{display:flex;align-items:center;gap:10px}`,
  `${ROOT} main[data-doc] > header figure > svg{flex:none;width:26px;height:26px}`,
  `${ROOT} main[data-doc] > header figcaption{font-size:12px;font-weight:500;letter-spacing:.06em;color:var(--doc-muted)}`,
  `${ROOT} figure{display:flex;flex-direction:column;gap:8px}`,
  `${ROOT} figcaption{font-size:13px;font-weight:600}`,
  `${ROOT} figure[data-chart]{padding:14px 16px;border:1px solid var(--doc-rule);border-radius:6px}`,
  `${ROOT} figure:not([data-chart]) > svg{fill:var(--doc-accent)}`,
  `${ROOT} main[data-doc] > footer{margin-top:28px;padding-top:12px;border-top:1px solid var(--doc-rule);font-size:12px;color:var(--doc-muted)}`,
  // A page wider than its pane keeps its scroll bars drawn (L628), and so
  // does a source table wider than its frame. The table's box is as tall as its
  // rows, so only its sideways bar shows.
  ...BAR_RULES.map(([part, body]) => bar(PAGE_BOXES, part, body)),
  ...BAR_RULES.map(([part, body]) => bar([SOURCE_TABLE], part, body)),
].join("\n")
