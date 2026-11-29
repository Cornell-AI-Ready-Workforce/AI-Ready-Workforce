// Visible text of each outermost heading, paragraph, link, button, label,
// definition row, and span in document order; element boundaries become spaces.
function textOf(node: Node): string {
  let out = ""
  node.childNodes.forEach((child) => {
    out += child.nodeType === Node.TEXT_NODE ? (child.textContent ?? "") : ` ${textOf(child)} `
  })
  return out
}

const READING_SELECTOR = "h1, h2, h3, p, a, button, label, dt, dd, span"

export function readingOrder(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll<HTMLElement>(READING_SELECTOR))
    .filter((node) => !node.parentElement?.closest(READING_SELECTOR) && !node.closest("[aria-hidden='true']"))
    .map((node) => textOf(node).replace(/\s+/g, " ").trim())
    .filter(Boolean)
}
