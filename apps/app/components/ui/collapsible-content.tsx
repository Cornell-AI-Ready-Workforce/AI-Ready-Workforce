"use client"

import { Collapsible as CollapsiblePrimitive } from "@base-ui/react/collapsible"

import { cn } from "@/lib/utils"

// The panel animates its height (Base UI measures it into
// --collapsible-panel-height) and its opacity at the open and close edges
// (DESIGN.md §3). Put borders, padding and margins on a child, so the
// panel's own box reaches 0 with no jump. `-m-1 p-1` gives a child's focus
// outline (2px with a 2px offset) room inside `overflow-hidden`; the
// padding and the negative margin cancel, so the layout does not move.
// The padding overlaps the bottom 4px of the trigger above, so the panel
// takes no pointer events and its children take them again: a click or
// hover on that strip reaches the trigger.
function CollapsibleContent({ className, ...props }: CollapsiblePrimitive.Panel.Props) {
  return (
    <CollapsiblePrimitive.Panel
      data-slot="collapsible-content"
      className={cn(
        "pointer-events-none -m-1 h-(--collapsible-panel-height) overflow-hidden p-1 *:pointer-events-auto transition-[height,opacity] duration-(--transition-duration-quick) ease-[cubic-bezier(0.4,0,0.2,1)] data-ending-style:h-0 data-ending-style:opacity-0 data-starting-style:h-0 data-starting-style:opacity-0 motion-reduce:transition-none",
        className
      )}
      {...props}
    />
  )
}

export { CollapsibleContent }
