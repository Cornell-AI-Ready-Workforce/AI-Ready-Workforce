"use client"

import { PopoverBackdrop } from "@/components/ui/popover"

import type { Spotlight } from "./tour-spotlight"

// The tour's dim, its lit edge and, on a do-it step, the shields around the
// spotlight. Split from cowork-tour.tsx, which may not grow (file-size baseline).

export function TourBackdrop({ doIt, spotlight }: { doIt: boolean; spotlight: Spotlight }) {
  const { spot: spotlightBox, ring: ringBox, corners } = spotlight
  // The dim and its lit edge share one box and corners, so the edge never crosses it.
  const spotlightStyle = {
    left: spotlightBox.left,
    top: spotlightBox.top,
    width: spotlightBox.width,
    height: spotlightBox.height,
    ...corners,
  }
  return (
    <PopoverBackdrop className={doIt ? "overflow-hidden pointer-events-none" : "overflow-hidden"}>
      {/* The cut-out paints nothing itself; its spread shadow is the dim, so
          the anchored element stays crisp while the rest of the workspace —
          the timebox included — reads through at partial opacity. */}
      <div
        data-cowork-tour-spotlight
        className="absolute rounded-[var(--radius-card)] opacity-45 shadow-[0_0_0_9999px_var(--color-heading)] transition-all duration-[180ms] ease-in-out motion-reduce:transition-none"
        style={spotlightStyle}
      />
      {/* The dim carries 45% opacity, so the edge is a full-opacity sibling
          on the same box, inset so it stays inside the cut-out. */}
      <div
        aria-hidden="true"
        data-cowork-tour-ring
        className="pointer-events-none absolute rounded-[var(--radius-card)] shadow-[inset_0_0_0_2px_var(--color-accent)] transition-all duration-[180ms] ease-in-out motion-reduce:transition-none"
        style={spotlightStyle}
      />
      {ringBox ? (
        <div aria-hidden="true" data-cowork-tour-control-ring className="pointer-events-none absolute rounded-full shadow-[0_0_0_2px_var(--color-accent)]" style={ringBox} />
      ) : null}
      {/* A do-it step's dim lets presses through, so these four take back
          everything around the spotlight. They hang off the same box, so they
          follow the anchor exactly as the cut-out does. */}
      {doIt ? (
        <>
          <div aria-hidden="true" data-cowork-tour-shield="top" className="pointer-events-auto absolute inset-x-0 top-0" style={{ height: Math.max(0, spotlightBox.top) }} />
          <div aria-hidden="true" data-cowork-tour-shield="bottom" className="pointer-events-auto absolute inset-x-0 bottom-0" style={{ top: spotlightBox.top + spotlightBox.height }} />
          <div aria-hidden="true" data-cowork-tour-shield="left" className="pointer-events-auto absolute left-0" style={{ top: spotlightBox.top, height: spotlightBox.height, width: Math.max(0, spotlightBox.left) }} />
          <div aria-hidden="true" data-cowork-tour-shield="right" className="pointer-events-auto absolute right-0" style={{ top: spotlightBox.top, height: spotlightBox.height, left: spotlightBox.left + spotlightBox.width }} />
        </>
      ) : null}
    </PopoverBackdrop>
  )
}
