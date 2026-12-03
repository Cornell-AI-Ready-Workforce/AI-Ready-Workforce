import { connection } from "next/server"
import { headers } from "next/headers"

import { OpsOrganizationsScreen } from "@/components/operator/ops-organizations-screen"
import { buildOrgHostBase } from "@/lib/org-host"

export const instant = false

export default async function OperatorPage() {
  await connection()

  return <OpsOrganizationsScreen orgHostBase={buildOrgHostBase((await headers()).get("host"))} />
}
