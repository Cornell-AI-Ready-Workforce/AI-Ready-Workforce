// An output's body text in Work carries data-output-body: the text editor.

// The event an editable output_html_v1 page answers by putting the caret at the
// end of its last body element (output-editing.ts focusBodyEnd).
export const OUTPUT_FOCUS_BODY_END = "aiw:output-focus-body-end"

// The tour's edit step: the caret goes to the end of the body, the text
// editor's textarea or an editable output page, so what the candidate types
// adds to the text.
export function focusOutputBodyEnd(root: ParentNode): void {
  const page = root.querySelector("[data-output-editable]")
  if (page) {
    page.dispatchEvent(new Event(OUTPUT_FOCUS_BODY_END, { bubbles: true }))
    return
  }
  const bodies = root.querySelectorAll<HTMLTextAreaElement>("textarea[data-output-body]")
  const body = bodies[bodies.length - 1]
  if (!body) return
  body.focus()
  body.setSelectionRange(body.value.length, body.value.length)
}
