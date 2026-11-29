import { type ReactNode } from "react"

import { Toaster } from "@/components/ui/sonner"

// Operator console shell — its own route group. Operators never enter staff or
// employer routes, so this layout carries no shared staff navigation. It uses
// the portal register (WS23) and renders through bridged tokens, so both
// themes resolve correctly.
export default function OperatorLayout({ children }: { children: ReactNode }) {
  return (
    <div data-register="portal" className="contents">
      {children}
      <Toaster position="bottom-right" />
    </div>
  )
}
