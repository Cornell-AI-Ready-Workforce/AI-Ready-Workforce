import { connection } from "next/server"

import { OpsUsageScreen } from "@/components/operator/ops-portal"

export const instant = false

export default async function OperatorUsagePage() {
  await connection()

  return <OpsUsageScreen />
}
