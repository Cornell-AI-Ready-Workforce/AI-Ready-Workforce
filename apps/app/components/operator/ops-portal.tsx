"use client"

import { lazy, Suspense, type ReactNode } from "react"

import {
  OperatorConsoleLoading,
  OperatorSessionGate,
  type ActiveOperatorSession,
} from "@/components/operator/operator-session-gate"

// Operations portal (WS23) on the platform host. Each route's screen loads
// only after sign-in, so the signed-out page ships the sign-in form alone, and
// each route loads only its own screen. An active stored session, or hover or
// focus on the sign-in form, starts the download. Operator JWTs live in sessionStorage, so every call
// runs client side through the operator BFF routes.

const loadOrganizations = () => import("@/components/operator/ops-organizations-screen")
const loadUsage = () => import("@/components/operator/ops-usage-screen")
// The org detail and the scenario screens share one module.
const loadOrgScenario = () => import("@/components/operator/ops-org-scenario-screens")

const OrganizationsContent = lazy(async () => ({ default: (await loadOrganizations()).OrganizationsContent }))
const UsageContent = lazy(async () => ({ default: (await loadUsage()).UsageContent }))
const OrganizationContent = lazy(async () => ({ default: (await loadOrgScenario()).OrganizationContent }))
const ScenariosContent = lazy(async () => ({ default: (await loadOrgScenario()).ScenariosContent }))
const ScenarioContent = lazy(async () => ({ default: (await loadOrgScenario()).ScenarioContent }))

function OpsPortal({
  load,
  children,
}: {
  load: () => Promise<unknown>
  children: (session: ActiveOperatorSession) => ReactNode
}) {
  return (
    <OperatorSessionGate preloadScreen={() => void load()}>
      {(session) => (
        <Suspense key={session.expiresAt} fallback={<OperatorConsoleLoading />}>
          {children(session)}
        </Suspense>
      )}
    </OperatorSessionGate>
  )
}

/** `orgHostBase` is the server-resolved host that org hosts sit under. */
export function OpsOrganizationsScreen({ orgHostBase }: { orgHostBase: string }) {
  return (
    <OpsPortal load={loadOrganizations}>
      {(session) => <OrganizationsContent session={session} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}

export function OpsUsageScreen() {
  return <OpsPortal load={loadUsage}>{(session) => <UsageContent session={session} />}</OpsPortal>
}

export function OpsOrganizationScreen({ organizationId, orgHostBase }: { organizationId: string; orgHostBase: string }) {
  return (
    <OpsPortal load={loadOrgScenario}>
      {(session) => <OrganizationContent session={session} organizationId={organizationId} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}

export function OpsScenariosScreen() {
  return <OpsPortal load={loadOrgScenario}>{(session) => <ScenariosContent session={session} />}</OpsPortal>
}

export function OpsScenarioScreen({ scenarioId, orgHostBase }: { scenarioId: string; orgHostBase: string }) {
  return (
    <OpsPortal load={loadOrgScenario}>
      {(session) => <ScenarioContent session={session} scenarioId={scenarioId} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}
