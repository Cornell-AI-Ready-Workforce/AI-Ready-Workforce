"use client"

import { useCallback, useState } from "react"
import { flushSync } from "react-dom"

import { cn } from "@/lib/utils"

const ELLIPSIS = "…"
const LAST_WORD_MAX = 20
const END_CHARACTERS = 12
// The cut counts whole characters, so it never splits an emoji or an accent
// from its letter. Firefox before 125, which includes the 115 release that old
// systems stay on, has no Intl.Segmenter: there the cut counts code points.
// Without the check, this module throws and the whole workspace fails to open.
const graphemes = typeof Intl.Segmenter === "function" ? new Intl.Segmenter(undefined, { granularity: "grapheme" }) : null

// L741: a file name in the Files & activity rail stays on one line. A name
// wider than the panel shows its start, "…", then the kept end: the text after
// the last space, or the last 12 characters when the name has no space or that
// word is longer than 20 characters. Spaces and hyphens before the "…" go.
// Returns the name when it fits (or when nothing is measured), the cut name,
// or null when even "…" and the kept end are too wide.
export function cutFileName(name: string, measure: (text: string) => number, width: number): string | null {
  if (width <= 0 || measure(name) <= width) return name
  const characters = graphemes ? Array.from(graphemes.segment(name), (part) => part.segment) : Array.from(name)
  const space = characters.lastIndexOf(" ")
  const lastWord = space < 0 ? 0 : characters.length - space - 1
  const endCount = lastWord > 0 && lastWord <= LAST_WORD_MAX ? lastWord : END_CHARACTERS
  if (endCount >= characters.length) return null
  const end = characters.slice(-endCount).join("")
  const cut = (count: number) => characters.slice(0, count).join("").replace(/[\s-]+$/, "") + ELLIPSIS + end
  if (measure(cut(0)) > width) return null
  // A longer start is never narrower, so a binary search finds the longest that fits.
  let low = 0
  let high = characters.length - endCount
  while (low < high) {
    const count = Math.ceil((low + high) / 2)
    if (measure(cut(count)) <= width) low = count
    else high = count - 1
  }
  return cut(low)
}

// A probe inside the name's own element measures text in the same font and
// font features. It does not wrap and collapses spaces as the row does. It is
// removed before the browser paints.
function cutToFit(node: HTMLElement, name: string): string | null {
  const probe = document.createElement("span")
  probe.style.cssText = "position:absolute;visibility:hidden;white-space:nowrap"
  node.append(probe)
  try {
    return cutFileName(name, (text) => {
      probe.textContent = text
      return probe.getBoundingClientRect().width
    }, node.getBoundingClientRect().width)
  } finally {
    probe.remove()
  }
}

// One line; a name too wide for the cut ends in a CSS ellipsis.
export function FileNameLine({ name, className }: { name: string; className?: string }) {
  const [shown, setShown] = useState<{ name: string; text: string | null }>({ name, text: name })
  // A callback ref, as in table-scroll.tsx: the cut follows the panel width and
  // the font swap. Resize and font updates flush at once, so no frame shows a
  // stale cut.
  const lineRef = useCallback((node: HTMLSpanElement | null) => {
    if (!node) return
    const update = () => {
      const text = cutToFit(node, name)
      setShown((current) => (current.name === name && current.text === text ? current : { name, text }))
    }
    const flush = () => flushSync(update)
    const observer = new ResizeObserver(flush)
    observer.observe(node)
    const fonts = typeof document.fonts === "undefined" ? null : document.fonts
    fonts?.addEventListener("loadingdone", flush)
    update()
    return () => {
      observer.disconnect()
      fonts?.removeEventListener("loadingdone", flush)
    }
  }, [name])
  const text = shown.name === name ? shown.text : name
  return (
    <span ref={lineRef} title={name} className={cn("block min-w-0 truncate", className)}>
      {text ?? name}
    </span>
  )
}
