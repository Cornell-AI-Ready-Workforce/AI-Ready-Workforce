// The spreadsheet profile (L601; owner pick: mock-up variant A): the platform's
// one stylesheet for a workbook or csv file under its profile root
// (data-aiw-profile="spreadsheet", artifact-preview.tsx). The body stays data
// (H4); this is the drawing only. Every value is a document token, so a
// scenario look reaches the active sheet tab and its font family (--doc-font);
// the header row stays neutral. The column letters and row numbers are drawn
// nodes: empty cells whose words are CSS generated content (data-aiw-text), so
// they never enter a selection, a quote or the accessibility tree. The table
// region's one horizontal scroll control is the Columns row (L597).

const ROOT = '[data-aiw-profile="spreadsheet"]'
const FONT = "var(--doc-font,var(--font-sans,system-ui,sans-serif))"
const CELL = ':is(th,td,[role="columnheader"],[role="cell"],[data-sheet])'
const HEADER = '[data-sheet-row="header"]'
const LETTERS = '[data-sheet-row="letters"]'
const RN = '[data-sheet="rn"]'
// The panel's last element is its table region, with no Columns row under it.
const TABLE_END = ".workbook-sheet-panel:has(> div > :last-child > .workspace-table-scroll:last-child)"

export const SPREADSHEET_CSS = [
  `${ROOT}{padding:16px;background:var(--doc-bg);color:var(--doc-fg);font-family:${FONT};font-size:13.5px;line-height:1.45}`,
  `${ROOT} .workspace-table-scroll{border:1px solid var(--doc-rule);border-radius:6px}`,
  `${ROOT} table{border-collapse:separate;border-spacing:0}`,
  `${ROOT} ${CELL}{padding:6px 10px;border-right:1px solid var(--doc-rule);border-bottom:1px solid var(--doc-rule);max-width:34ch;white-space:normal;overflow-wrap:anywhere;text-align:left;vertical-align:top;font-weight:400}`,
  `${ROOT} ${CELL}:last-child{border-right:0}`,
  `${ROOT} :is(tbody > tr,[role="row"]):last-child > ${CELL}{border-bottom:0}`,
  `${ROOT} [data-numeric]{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}`,
  // Column letters, frozen at the top.
  `${ROOT} ${LETTERS} > ${CELL}{position:sticky;top:0;z-index:2;height:26px;padding:3px 10px;background:var(--doc-surface);font-size:12px;font-weight:500;line-height:20px;color:var(--doc-muted);text-align:center;user-select:none}`,
  // The header row: neutral, bold, a 2 px rule under it, frozen under the letters.
  `${ROOT} ${HEADER} > ${CELL}{position:sticky;top:26px;z-index:2;background:var(--doc-bg);font-weight:600;box-shadow:inset 0 -2px 0 var(--doc-rule)}`,
  // Row numbers, frozen at the left; the identity column is frozen after them.
  `${ROOT} ${RN}{position:sticky;left:0;z-index:1;width:40px;min-width:40px;padding:6px 0;background:var(--doc-surface);font-size:12px;line-height:20px;color:var(--doc-muted);text-align:center;font-variant-numeric:tabular-nums;user-select:none}`,
  `${ROOT} ${RN} + ${CELL}{position:sticky;left:40px;z-index:1;max-width:180px;background:var(--doc-bg);border-right:1px solid var(--doc-muted)}`,
  `${ROOT} ${HEADER} > ${RN}{z-index:3;background:var(--doc-surface)}`,
  `${ROOT} ${HEADER} > ${RN} + ${CELL}{z-index:3}`,
  `${ROOT} ${LETTERS} > ${RN}{z-index:4}`,
  `${ROOT} ${LETTERS} > ${RN} + ${CELL}{z-index:3;background:var(--doc-surface)}`,
  // A grid sheet's rows hold their cells, so its two top rows are frozen whole.
  `${ROOT} div${LETTERS}{position:sticky;top:0;z-index:4}`,
  `${ROOT} div${HEADER}{position:sticky;top:26px;z-index:3}`,
  `${ROOT} [data-aiw-text]::before{content:attr(data-aiw-text)}`,
  // The sheet tab strip under the sheet; the active tab takes the accent.
  `${ROOT} .workbook-sheet-tabs [role="tablist"]{min-height:36px;padding:0 6px;border:1px solid var(--doc-rule);border-radius:6px;background:var(--doc-surface)}`,
  `${ROOT} .workbook-sheet-tabs [role="tab"]{min-height:36px;font-size:13px;color:var(--doc-muted);background:transparent;border-color:var(--doc-rule);box-shadow:none}`,
  `${ROOT} .workbook-sheet-tabs [role="tab"]:hover{color:var(--doc-fg)}`,
  `${ROOT} .workbook-sheet-tabs [role="tab"][aria-selected="true"]{margin-top:-1px;font-weight:600;color:var(--doc-accent);background:var(--doc-bg);box-shadow:inset 0 -2px 0 var(--doc-accent)}`,
  // A sheet that ends in its table joins the strip; after the Columns row or
  // text the strip sits 8 px below.
  `${ROOT} .workbook-sheet-tabs{margin-top:8px}`,
  `${ROOT} ${TABLE_END} .workspace-table-scroll:last-child{border-bottom-left-radius:0;border-bottom-right-radius:0}`,
  `${ROOT} ${TABLE_END} + .workbook-sheet-tabs{margin-top:-1px}`,
  `${ROOT} ${TABLE_END} + .workbook-sheet-tabs [role="tablist"]{border-top:0;border-top-left-radius:0;border-top-right-radius:0}`,
].join("\n")
