import { type ReactNode } from "react"

// Org-host staff sign-in and account setup (WS23), in the portal register.
export default function OrgAuthLayout({ children }: { children: ReactNode }) {
  return (
    <div data-register="portal" className="contents">
      {children}
    </div>
  )
}
