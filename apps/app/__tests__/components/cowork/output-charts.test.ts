/**
 * Bar chart category labels (L706): the label column takes up to 45% of the
 * chart width; a longer label wraps at a space onto a second line, a
 * parenthesised group that fits the column stays on one line, a word wider
 * than the column ends in "…", and a label has at most two lines. When any
 * label wraps, every row grows by one line, so the bars stay evenly spaced.
 */

import { describe, expect, it } from "vitest"

import { drawChart } from "@/components/candidate/cowork/formats/output/output-charts"

// jsdom lays nothing out, so the chart draws at its default 520 px: the label
// column holds 234 px, 32 characters at the per-character estimate.
function barChart(labels: string[]): Element {
  const rows = labels.map((label, index) => `<tr><td>${label}</td><td>${index + 1}</td></tr>`).join("")
  document.body.innerHTML = `<figure data-chart="bar"><table><thead><tr><th>Center</th><th>Past (%)</th></tr></thead><tbody>${rows}</tbody></table></figure>`
  const figure = document.querySelector("figure")!
  drawChart(figure)
  return figure
}

const labelTexts = (figure: Element) =>
  Array.from(figure.querySelectorAll('text.aiw-chart-label[text-anchor="end"]'), (text) => text.textContent ?? "")
const barTops = (figure: Element) => Array.from(figure.querySelectorAll("rect.aiw-chart-fill-1"), (rect) => Number(rect.getAttribute("y")))

describe("bar chart labels", () => {
  it("keeps short labels on one line and the rows at their base height", () => {
    const figure = barChart(["PDX (2,093 past)", "DEN (4,868 past)", "ATL (3,665 past)"])
    expect(labelTexts(figure)).toEqual(["PDX (2,093 past)", "DEN (4,868 past)", "ATL (3,665 past)"])
    const tops = barTops(figure)
    expect([tops[1] - tops[0], tops[2] - tops[1]]).toEqual([28, 28])
  })

  it("wraps a label wider than the column at a space onto a second line", () => {
    const figure = barChart(["PVD Providence-Warwick-Cranston (2,612 past)", "ATL Atlanta (3,665 past)"])
    expect(labelTexts(figure)).toEqual(["PVD Providence-Warwick-Cranston", "(2,612 past)", "ATL Atlanta (3,665 past)"])
  })

  it("keeps a parenthesised group together on the second line", () => {
    const figure = barChart(["PDX Portland-Vancouver WA (2,093 past)"])
    expect(labelTexts(figure)).toEqual(["PDX Portland-Vancouver WA", "(2,093 past)"])
  })

  it("wraps a parenthesised group wider than the column by its words", () => {
    const figure = barChart(["ATL (Hartsfield-Jackson Atlanta International)"])
    expect(labelTexts(figure)).toEqual(["ATL (Hartsfield-Jackson Atlanta", "International)"])
  })

  it("wraps a label with no parentheses at the last space that fits", () => {
    const figure = barChart(["Providence Warwick Cranston Pawtucket East"])
    expect(labelTexts(figure)).toEqual(["Providence Warwick Cranston", "Pawtucket East"])
  })

  it("ends a word wider than the column in an ellipsis", () => {
    const word = "x".repeat(40)
    expect(labelTexts(barChart([word]))).toEqual([`${"x".repeat(31)}…`])
  })

  it("draws at most two lines and ends the second in an ellipsis", () => {
    const lines = labelTexts(barChart(["alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu"]))
    expect(lines).toEqual(["alpha beta gamma delta epsilon", "zeta eta theta iota kappa lambd…"])
  })

  it("grows every row for two lines when any label wraps, so the bars stay evenly spaced", () => {
    const short = barChart(["PDX", "DEN", "ATL"])
    const shortHeight = Number(short.querySelector("svg")!.getAttribute("viewBox")!.split(" ")[3])
    const figure = barChart(["PDX", "PVD Providence-Warwick-Cranston (2,612 past)", "ATL"])
    const tops = barTops(figure)
    expect([tops[1] - tops[0], tops[2] - tops[1]]).toEqual([42, 42])
    expect(Number(figure.querySelector("svg")!.getAttribute("viewBox")!.split(" ")[3])).toBe(shortHeight + 3 * 14)
  })
})
