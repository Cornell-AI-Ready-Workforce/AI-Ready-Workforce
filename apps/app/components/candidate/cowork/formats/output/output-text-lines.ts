// The lines History counts for an output revision's line delta, from its
// output_text_v1 projection (architecture/output-html-v1.md § Text
// projection): the title, the email fields, then the body in document order,
// into lists, tables, charts and slides. A table row is one line.

const TEXT_KEYS = new Set(["title", "text", "caption", "notes"])

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

export function outputTextLines(node: unknown): string[] {
  if (Array.isArray(node)) return node.flatMap(outputTextLines)
  if (!isRecord(node)) return []
  if (Array.isArray(node.cells)) {
    return [node.cells.map((cell) => (isRecord(cell) && typeof cell.text === "string" ? cell.text : "")).join(" | ")]
  }
  return Object.entries(node).flatMap(([key, value]) => (typeof value === "string" ? (TEXT_KEYS.has(key) ? [value] : []) : outputTextLines(value)))
}
