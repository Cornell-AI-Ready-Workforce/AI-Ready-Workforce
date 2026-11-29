import { connection } from "next/server"
import { headers } from "next/headers"

import { OpsScenarioScreen } from "@/components/operator/ops-portal"
import { buildOrgHostBase } from "@/lib/org-host"

export const instant = false

export default async function OperatorScenarioPage({
  params,
}: {
  params: Promise<{ scenarioId: string }>
}) {
  await connection()

  const { scenarioId } = await params
  return <OpsScenarioScreen scenarioId={scenarioId} orgHostBase={buildOrgHostBase((await headers()).get("host"))} />
}
