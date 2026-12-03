import { connection } from "next/server"

import { OpsUsageScreen } from "@/components/operator/ops-usage-screen"

export const instant = false

export default async function OperatorUsagePage() {
  await connection()

  return <OpsUsageScreen />
}
