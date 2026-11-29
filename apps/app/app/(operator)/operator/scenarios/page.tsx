import { connection } from "next/server"

import { OpsScenariosScreen } from "@/components/operator/ops-portal"

export const instant = false

export default async function OperatorScenariosPage() {
  await connection()

  return <OpsScenariosScreen />
}
