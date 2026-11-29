// The charts the app draws for figure[data-chart] (architecture/output-html-v1.md
// § Charts): the figure's table holds the data; the app draws the chart above
// it, outside the stored HTML, and draws it again when a cell changes. The
// drawn shapes carry the app's own classes, which the app's rules colour with
// --chart-1 … --chart-6 in column order. Plain DOM, no React.

const SVG = "http://www.w3.org/2000/svg"
const RENDER_MARKER = "data-aiw-render"
const KINDS = new Set(["bar", "column", "line"])
const VALUE = /^[+-]?[$€£¥]?\d+(?:,\d{3})*(?:\.\d+)?%?$/
const FONT = 12
const DEFAULT_WIDTH = 520
const MAX_DRAWN = 1e15
// Tick labels show at most this many decimals; a smaller step shows scientific notation.
const MAX_DECIMALS = 6

export type ChartData = {
  kind: "bar" | "column" | "line"
  categories: string[]
  // Each value as a number (null for a gap) and as written in its cell.
  series: Array<{ name: string; values: Array<number | null>; raw: string[] }>
}

/** A value cell as a number; an empty cell is a gap (null), as is anything the validator would refuse. */
export function chartValue(text: string): number | null {
  const value = text.trim()
  if (!VALUE.test(value)) return null
  const number = Number(value.replace(/[$€£¥,%+]/g, ""))
  // A value too large to draw against the others is a gap, never Infinity on the axis.
  return Number.isFinite(number) && Math.abs(number) <= MAX_DRAWN ? number : null
}

function cellText(cell: Element | undefined): string {
  return (cell?.textContent ?? "").trim()
}

export function readChart(figure: Element): ChartData | null {
  const kind = figure.getAttribute("data-chart") ?? ""
  const table = Array.from(figure.children).find((child) => child.localName === "table")
  if (!KINDS.has(kind) || !table) return null
  const rows = Array.from(table.querySelectorAll("tr"))
  const head = rows.find((row) => row.parentElement?.localName === "thead") ?? rows[0]
  if (!head) return null
  const body = rows.filter((row) => row !== head && row.parentElement?.localName !== "thead")
  const names = Array.from(head.children).slice(1).map((cell) => cellText(cell))
  return {
    kind: kind as ChartData["kind"],
    categories: body.map((row) => cellText(row.children[0])),
    series: names.map((name, index) => {
      const raw = body.map((row) => cellText(row.children[index + 1]))
      return { name, values: raw.map(chartValue), raw }
    }),
  }
}

function niceStep(raw: number): number {
  if (!(raw > 0)) return 1
  const power = 10 ** Math.floor(Math.log10(raw))
  const fraction = raw / power
  return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10) * power
}

// The decimals a step needs to show exactly, from its exponent and mantissa:
// 2.5 needs one, 0.25 two, 2.5e-7 eight, 5 none. The mantissa's digits are
// found within a tolerance relative to it, so a tiny step never reads as whole.
function stepDecimals(step: number): number {
  const exponent = Math.floor(Math.log10(step))
  const mantissa = step / 10 ** exponent
  let digits = 0
  while (digits < 15 && Math.abs(mantissa * 10 ** digits - Math.round(mantissa * 10 ** digits)) > 1e-9 * mantissa * 10 ** digits) digits += 1
  return Math.max(0, digits - exponent)
}

// Fixed decimals, or scientific notation with 3 significant digits past
// MAX_DECIMALS; either drops trailing zeros (5, not 5.0), as office charts do.
function tickLabel(tick: number, decimals: number): string {
  if (tick === 0) return "0"
  if (decimals <= MAX_DECIMALS) return String(Number(tick.toFixed(decimals)))
  return tick.toExponential(2).replace(/\.?0+e/, "e")
}

type Axis = { low: number; high: number; ticks: number[]; label: (tick: number) => string }

// The value axis: from at most zero to at least zero, in four or so nice steps.
function axis(values: number[]): Axis {
  const low = Math.min(0, ...values)
  const high = Math.max(0, ...values)
  const step = niceStep((high - low || 1) / 4)
  const start = Math.floor(low / step + 1e-9) * step
  const end = Math.ceil(high / step - 1e-9) * step || step
  const ticks: number[] = []
  for (let index = 0; index <= 12 && start + index * step <= end + step / 2; index += 1) {
    const tick = start + index * step
    // Float error must not move the zero line off zero.
    ticks.push(Math.abs(tick) < step / 2 ? 0 : tick)
  }
  const decimals = stepDecimals(step)
  return { low: start, high: end, ticks, label: (tick) => tickLabel(tick, decimals) }
}

type Draw = (tag: string, attributes: Record<string, string | number>, text?: string) => void

function legend(draw: Draw, data: ChartData, width: number): number {
  if (data.series.length < 2) return 0
  let x = 0
  data.series.forEach((series, index) => {
    draw("rect", { class: `aiw-chart-fill-${index + 1}`, x, y: 2, width: 10, height: 10, rx: 2 })
    draw("text", { class: "aiw-chart-label", x: x + 14, y: 11, "font-size": FONT }, series.name)
    x = Math.min(width, x + 24 + series.name.length * FONT * 0.6)
  })
  return 22
}

// A label's drawn width, estimated per character as the rest of this file does.
const textWidth = (text: string) => text.length * FONT * 0.6

// Text wider than max ends in "…" where it fits.
function fitText(text: string, max: number): string {
  if (textWidth(text) <= max) return text
  return `${text.slice(0, Math.max(1, Math.floor(max / (FONT * 0.6)) - 1)).trimEnd()}…`
}

// Words, with a parenthesised group joined into one unit.
function labelUnits(label: string): string[] {
  const units: string[] = []
  let open = false
  for (const word of label.split(/\s+/)) {
    if (open) units[units.length - 1] += ` ${word}`
    else units.push(word)
    open = open ? !word.includes(")") : word.lastIndexOf("(") > word.lastIndexOf(")")
  }
  return units
}

// L706: a bar label wider than its column wraps at a space onto a second line;
// a parenthesised group that fits stays whole; a word wider than the column, or text past the second line, ends in "…".
function labelLines(label: string, max: number): string[] {
  if (textWidth(label) <= max) return [label]
  const words = labelUnits(label).flatMap((unit) => (textWidth(unit) <= max ? [unit] : unit.split(" ").map((part) => fitText(part, max))))
  const lines: string[] = []
  for (const word of words) {
    const last = lines.at(-1)
    if (last !== undefined && textWidth(`${last} ${word}`) <= max) lines[lines.length - 1] = `${last} ${word}`
    else lines.push(word)
  }
  return lines.length > 2 ? [lines[0], fitText(lines.slice(1).join(" "), max)] : lines
}

function drawBars(draw: Draw, data: ChartData, width: number, top: number): number {
  const values = data.series.flatMap((series) => series.values).filter((value): value is number => value !== null)
  const { low, high, ticks, label: tickLabel } = axis(values)
  // The label column takes up to 45% of the width (L706).
  const labelMax = width * 0.45
  const lines = data.categories.map((label) => labelLines(label, labelMax))
  const labelWidth = Math.min(labelMax, Math.max(40, ...lines.flat().map(textWidth))) + 8
  const bar = 14
  const barsHeight = data.series.length * (bar + 2) + 12
  // When any label wraps, every row has room for two lines, so the bars stay evenly spaced.
  const extra = lines.some((rowLines) => rowLines.length > 1) ? 14 : 0
  const rowHeight = barsHeight + extra
  const plotBottom = top + data.categories.length * rowHeight
  // Room on the right for the longest value beside its bar.
  const valueWidth = Math.max(0, ...data.series.flatMap((series) => series.raw.map((raw) => raw.length))) * FONT * 0.6 + 12
  const x = (value: number) => labelWidth + ((width - labelWidth - valueWidth) * (value - low)) / (high - low || 1)
  for (const tick of ticks) {
    draw("line", { class: tick === 0 ? "aiw-chart-base" : "aiw-chart-grid", x1: x(tick), x2: x(tick), y1: top, y2: plotBottom })
    draw("text", { class: "aiw-chart-tick", x: x(tick), y: plotBottom + FONT + 4, "font-size": FONT - 1, "text-anchor": "middle" }, tickLabel(tick))
  }
  lines.forEach((rowLines, row) => {
    const rowTop = top + row * rowHeight + 6 + extra / 2
    const baseline = rowTop + (barsHeight - 12) / 2 + FONT / 2 - 1
    rowLines.forEach((line, index) => {
      draw("text", { class: "aiw-chart-label", x: labelWidth - 8, y: baseline - (rowLines.length - 1) * 7 + index * 14, "font-size": FONT, "text-anchor": "end" }, line)
    })
    data.series.forEach((series, index) => {
      const value = series.values[row]
      if (value === null) return
      const from = x(Math.min(0, value))
      const top = rowTop + index * (bar + 2)
      draw("rect", { class: `aiw-chart-fill-${index + 1}`, x: from, y: top, width: Math.max(1, Math.abs(x(value) - x(0))), height: bar, rx: 2 })
      // The value beside its bar, as in the approved mock-up.
      draw("text", { class: "aiw-chart-label", x: x(Math.max(0, value)) + 6, y: top + bar - 3, "font-size": FONT - 1, "font-weight": 600 }, data.series[index].raw[row])
    })
  })
  return plotBottom + FONT + 8
}

function drawColumns(draw: Draw, data: ChartData, width: number, top: number, line: boolean): number {
  const values = data.series.flatMap((series) => series.values).filter((value): value is number => value !== null)
  const { low, high, ticks, label: tickLabel } = axis(values)
  const left = Math.max(...ticks.map((tick) => tickLabel(tick).length)) * FONT * 0.6 + 10
  const plotHeight = 180
  const plotBottom = top + plotHeight
  const step = (width - left - 4) / Math.max(1, data.categories.length)
  const y = (value: number) => plotBottom - (plotHeight * (value - low)) / (high - low || 1)
  for (const tick of ticks) {
    draw("line", { class: tick === 0 ? "aiw-chart-base" : "aiw-chart-grid", x1: left, x2: width - 4, y1: y(tick), y2: y(tick) })
    draw("text", { class: "aiw-chart-tick", x: left - 6, y: y(tick) + FONT / 2 - 2, "font-size": FONT - 1, "text-anchor": "end" }, tickLabel(tick))
  }
  data.categories.forEach((label, column) => {
    draw("text", { class: "aiw-chart-label", x: left + step * (column + 0.5), y: plotBottom + FONT + 4, "font-size": FONT, "text-anchor": "middle" }, label)
  })
  data.series.forEach((series, index) => {
    if (line) {
      // A gap breaks the line.
      let path = ""
      let open = false
      series.values.forEach((value, column) => {
        if (value === null) {
          open = false
          return
        }
        path += `${open ? "L" : "M"}${left + step * (column + 0.5)},${y(value)}`
        open = true
        draw("circle", { class: `aiw-chart-fill-${index + 1}`, cx: left + step * (column + 0.5), cy: y(value), r: 3 })
      })
      if (path) draw("path", { class: `aiw-chart-line-${index + 1}`, d: path })
      return
    }
    const band = (step * 0.7) / data.series.length
    series.values.forEach((value, column) => {
      if (value === null) return
      const from = y(Math.max(0, value))
      draw("rect", { class: `aiw-chart-fill-${index + 1}`, x: left + step * column + step * 0.15 + band * index, y: from, width: Math.max(1, band - 2), height: Math.max(1, Math.abs(y(value) - y(0))), rx: 2 })
    })
  })
  return plotBottom + FONT + 8
}

/** Draws (or draws again) one figure's chart, above its table. */
export function drawChart(figure: Element): void {
  const data = readChart(figure)
  const table = Array.from(figure.children).find((child) => child.localName === "table")
  if (!data || !table) return
  const ownerDocument = figure.ownerDocument
  let box = Array.from(figure.children).find((child) => child.hasAttribute(RENDER_MARKER))
  if (!box) {
    box = ownerDocument.createElement("div")
    box.setAttribute(RENDER_MARKER, "")
    box.setAttribute("data-chart-render", "")
    table.before(box)
  }
  const width = Math.max(260, Math.round(box.clientWidth || DEFAULT_WIDTH))
  const svg = ownerDocument.createElementNS(SVG, "svg")
  const draw: Draw = (tag, attributes, text) => {
    const node = ownerDocument.createElementNS(SVG, tag)
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value))
    if (text !== undefined) node.textContent = text
    svg.append(node)
  }
  const top = legend(draw, data, width) + 4
  const height = data.kind === "bar" ? drawBars(draw, data, width, top) : drawColumns(draw, data, width, top, data.kind === "line")
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`)
  // The table holds the same data for assistive technology and scoring.
  svg.setAttribute("aria-hidden", "true")
  box.replaceChildren(svg)
}

export function drawCharts(root: ParentNode): void {
  for (const figure of root.querySelectorAll("figure[data-chart]")) drawChart(figure)
}
