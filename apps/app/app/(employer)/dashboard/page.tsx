import type { Metadata } from "next"
import { OrgDashboardRoute } from "@/components/portal/org-portal-routes"

export const instant = false
export const metadata: Metadata = { title: "Dashboard" }

export default async function DashboardPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>
}) {
  return <OrgDashboardRoute searchParams={searchParams} />
}
