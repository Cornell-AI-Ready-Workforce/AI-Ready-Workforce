import type { Metadata } from "next"
import { OrgTeamRoute } from "@/components/portal/org-portal-routes"

export const instant = false
export const metadata: Metadata = { title: "Team" }

export default async function TeamPage() {
  return <OrgTeamRoute />
}
