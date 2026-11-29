"use client"

import { useMemo, useState } from "react"

import { flattenDeckText } from "@/components/candidate/cowork/deck-selection"

import { type OutputDocument, readOutputDocument } from "./output-document"
import { createOutputDraft, isOutputDirty, type OutputDraft } from "./output-editor"

export type OutputView = {
  // Null when the file is not an output, or the validator refuses it.
  document: OutputDocument | null
  // The live copy the page shows and the editor changes.
  draft: OutputDraft | null
  // Bumps on every edit, so views of the draft read it again.
  version: number
  slide: number
  setSlide: (slide: number) => void
  slideCount: number
  // The current slide's notes text; null when it has no notes element.
  notes: string | null
  notesOpen: boolean
  toggleNotes: () => void
  edited: () => void
  // Ids a new element never takes: those of unresolved changes kept outside the draft.
  reserved: ReadonlySet<string>
  // H16: records a slide's overflow (px) in the saved file the draft was made on.
  measureOverflow: (source: string, slideId: string, overflow: number) => void
  // The slides whose overflow grew from the saved file shown before this one.
  overflowGrown: number[]
}

const NO_IDS: ReadonlySet<string> = new Set()
// Rounding in layout is not growth.
const OVERFLOW_TOLERANCE_PX = 1

type Overflow = { source: string | null; current: Record<string, number>; previous: Record<string, number> | null }

/** The slides (by number) whose overflow grew; a slide new in this file grows from zero. */
export function grownSlides(previous: Record<string, number> | null, current: Record<string, number>, numberOf: (id: string) => number | null): number[] {
  if (!previous) return []
  return Object.entries(current)
    .filter(([id, overflow]) => overflow > (previous[id] ?? 0) + OVERFLOW_TOLERANCE_PX)
    .flatMap(([id]) => {
      const number = numberOf(id)
      return number === null ? [] : [number]
    })
    .sort((left, right) => left - right)
}

// One read document and one draft per file content: the mounted shadow tree
// follows their identity, so a render with the same content never remounts
// it. An adopted draft made from the same content (Return to editor's
// rebased draft) takes the place of a fresh one.
export function useOutputView(
  html: string | null,
  onDraftChange?: (dirty: boolean) => void,
  adopted: OutputDraft | null = null,
  reserved: ReadonlySet<string> = NO_IDS,
): OutputView {
  const document = useMemo(() => (html === null ? null : readOutputDocument(html).document), [html])
  const draft = useMemo(
    () => (adopted && adopted.source === html ? adopted : document && html !== null ? createOutputDraft(document, html) : null),
    [adopted, document, html],
  )
  const [chosenSlide, setSlide] = useState(1)
  const [notesOpen, setNotesOpen] = useState(false)
  const [draftState, setDraftState] = useState<{ draft: OutputDraft | null; version: number }>({ draft: null, version: 0 })
  // Each saved file's slide overflow, and the one shown before it (the file a
  // save or an Assistant update replaced). Kept from the previous render.
  const [overflow, setOverflow] = useState<Overflow>({ source: html, current: {}, previous: null })
  if (overflow.source !== html) {
    setOverflow({ source: html, current: {}, previous: Object.keys(overflow.current).length > 0 ? overflow.current : null })
  }
  const version = draftState.draft === draft ? draftState.version : (draft?.version ?? 0)
  const slides = draft && document?.profile === "deck" ? Array.from(draft.main.children).filter((child) => child.matches("section[data-slide]")) : []
  const slide = slides.length > 0 ? Math.min(chosenSlide, slides.length) : 1
  const notesElement = Array.from(slides[slide - 1]?.children ?? []).find((child) => child.matches("aside[data-notes]")) ?? null
  const numberOf = (id: string) => {
    const number = Number(slides.find((section) => section.getAttribute("data-id") === id)?.getAttribute("data-slide"))
    return Number.isInteger(number) ? number : null
  }
  return {
    document,
    draft,
    version,
    slide,
    setSlide,
    slideCount: slides.length,
    notes: notesElement ? flattenDeckText(notesElement) : null,
    notesOpen,
    toggleNotes: () => setNotesOpen((open) => !open),
    edited: () => {
      if (!draft) return
      setDraftState({ draft, version: draft.version })
      onDraftChange?.(isOutputDirty(draft))
    },
    reserved,
    measureOverflow: (source, slideId, px) => {
      setOverflow((current) => (current.source === source && !(slideId in current.current)
        ? { ...current, current: { ...current.current, [slideId]: px } }
        : current))
    },
    overflowGrown: grownSlides(overflow.previous, overflow.current, numberOf),
  }
}
