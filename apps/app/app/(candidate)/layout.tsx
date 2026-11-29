import { Toaster } from "@/components/ui/sonner"

import "./candidate-surface.css"

export default function CandidateLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <div data-register="candidate" className="contents">
      {children}
      <Toaster position="bottom-right" />
    </div>
  )
}
