import { connection } from "next/server"

import { OperatorPortalView } from "@/components/operator/operator-portal-view"

export const instant = false

export default async function OperatorViewDashboardPage({ params }: { params: Promise<{ id: string }> }) {
  await connection()

  const { id } = await params
  return <OperatorPortalView organizationId={id} page="dashboard" />
}
