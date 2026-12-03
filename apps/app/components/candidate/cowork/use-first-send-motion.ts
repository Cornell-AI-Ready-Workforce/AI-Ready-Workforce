import { useRef, useState } from "react"
import { flushSync } from "react-dom"

import { motion } from "@/design/tokens"

// idle: no send yet. leaving: the assistant row fades out over the thread.
// done: the row is gone.
type FirstSendPhase = "idle" | "leaving" | "done"

// L734: an empty chat shows the assistant row and the composer in the middle of
// the chat card. The first send puts the chat in its bottom layout at once, so
// the thread and the composer never wait on a motion event. Three Web
// Animations then play one moving element per step on that layout: the row
// fades out where it was, the composer moves from its old place to the bottom,
// and the thread fades in. Each animation holds its start state through its
// delay (fill: "backwards") and rests at the layout's own state, so an
// animation that never runs leaves the chat readable. Under reduced motion
// nothing animates.
export function useFirstSendMotion({ empty, available }: { empty: boolean; available: boolean }) {
  const [{ phase, rowTop }, setMotion] = useState<{ phase: FirstSendPhase; rowTop: number }>({
    phase: "idle",
    rowTop: 0,
  })
  const rowRef = useRef<HTMLDivElement>(null)
  const composerRef = useRef<HTMLDivElement>(null)
  const threadRef = useRef<HTMLDivElement | null>(null)
  const animations = useRef<Animation[]>([])
  // A conversation that loads with items leaves the centred state with no motion.
  const centred = available && empty && phase === "idle"
  const rowLeaving = available && phase === "leaving"

  const animate = () => {
    // Centred means the row and the composer are mounted.
    const row = rowRef.current!
    const composer = composerRef.current!
    // The form's bottom edge: the starting hint below it and the draft above it
    // leave the composer when the send lands, and neither may move the form.
    const formBottom = () => composer.querySelector("form")!.getBoundingClientRect().bottom
    const startBottom = formBottom()
    flushSync(() => setMotion({ phase: "leaving", rowTop: row.offsetTop }))
    const distance = startBottom - formBottom()
    const { quick, drawer } = motion.duration
    const fade = row.animate([{ opacity: 1 }, { opacity: 0 }], {
      duration: quick,
      easing: motion.easing.exit,
      fill: "forwards",
    })
    const end = () => setMotion((current) => (current.phase === "leaving" ? { phase: "done", rowTop: 0 } : current))
    void fade.finished.then(end, end)
    animations.current = [
      fade,
      composer.animate([{ transform: `translateY(${distance}px)` }, { transform: "none" }], {
        duration: drawer,
        delay: quick,
        easing: motion.easing.standard,
        fill: "backwards",
      }),
    ]
    if (threadRef.current) {
      animations.current.push(
        threadRef.current.animate([{ opacity: 0 }, { opacity: 1 }], {
          duration: quick,
          delay: quick + drawer,
          easing: motion.easing.enter,
          fill: "backwards",
        }),
      )
    }
  }

  // Wraps each send from the composer and from Try it. A first send that fails
  // before it is saved leaves the chat empty, so the centred layout returns.
  const send = (run: () => Promise<boolean> | void) => {
    if (!centred) return run()
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setMotion({ phase: "done", rowTop: 0 })
    } else {
      animate()
    }
    const sent = run()
    void Promise.resolve(sent).then((persisted) => {
      if (persisted !== false) return
      for (const animation of animations.current) animation.cancel()
      setMotion({ phase: "idle", rowTop: 0 })
    })
    return sent
  }

  return { centred, rowLeaving, rowTop, rowRef, composerRef, threadRef, send }
}
