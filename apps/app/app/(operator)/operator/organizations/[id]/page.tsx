import { connection } from "next/server"
import { headers } from "next/headers"

import { OpsOrganizationScreen } from "@/components/operator/ops-portal"
import { buildOrgHostBase } from "@/lib/org-host"

export const instant = false

export default async function OperatorOrganizationPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  await connection()

  const { id } = await params
  return <OpsOrganizationScreen organizationId={id} orgHostBase={buildOrgHostBase((await headers()).get("host"))} />
}
