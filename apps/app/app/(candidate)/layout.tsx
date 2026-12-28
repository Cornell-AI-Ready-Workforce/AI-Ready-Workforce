import "./candidate-surface.css"

export default function CandidateLayout({
  children,
}: {
  children: React.ReactNode
}) {
  return (
    <div data-register="candidate" className="contents">
      {children}
    </div>
  )
}
