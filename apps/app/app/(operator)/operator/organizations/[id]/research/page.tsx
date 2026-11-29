import { connection } from "next/server"

import { OperatorConsole } from "@/components/operator/operator-console"

export const instant = false

// The pre-WS23 org detail (activity and run exports), moved here unchanged.
export default async function OperatorOrganizationResearchPage({
  params,
}: {
  params: Promise<{ id: string }>
}) {
  await connection()

  const { id } = await params
  return <OperatorConsole organizationId={id} />
}
