"use client"

import { NotebookTextIcon } from "lucide-react"

import { Button } from "@/components/ui/button"

/** A deck's notes state: the current slide's notes (null when it has none) and whether they show. */
export type NotesView = {
  notes: string | null
  notesOpen: boolean
  toggleNotes: () => void
}

// In the Output tab row, as in the approved mock-up (or under a History
// revision's filmstrip); the notes text shows under the filmstrip. Absent
// when the current slide has no notes. Shared by the deck_html_v1 deck and
// the output_html_v1 deck profile.
export function NotesToggle({ view }: { view: NotesView }) {
  if (view.notes === null) return null
  return (
    <Button
      type="button"
      variant="ghost"
      size="sm"
      aria-pressed={view.notesOpen}
      onClick={view.toggleNotes}
      className="aria-pressed:bg-[var(--color-accent-tint-hi)]"
    >
      <NotebookTextIcon aria-hidden="true" />
      Notes
    </Button>
  )
}
