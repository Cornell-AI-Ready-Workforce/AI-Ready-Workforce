import { connection } from "next/server"
import { notFound } from "next/navigation"
import { type ReactNode } from "react"
import { usesOrgPortal } from "@/lib/org-portal-mode"

export const instant = false

export default async function EmployerLayout({ children }: { children: ReactNode }) {
  await connection()
  if (!(await usesOrgPortal())) notFound()
  return <div data-register="portal" className="contents">{children}</div>
}
