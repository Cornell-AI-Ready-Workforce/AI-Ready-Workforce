"use client"

import { Suspense, type ReactNode } from "react"

import {
  OperatorConsoleLoading,
  OperatorSessionGate,
  type ActiveOperatorSession,
} from "@/components/operator/operator-session-gate"
import { keepLoaded, loadedOrLazy } from "@/lib/loaded-or-lazy"

// Operations portal (WS23) on the platform host. Each route's screen loads
// only after sign-in, so the signed-out page ships the sign-in form alone, and
// each route loads only its own screen. Hover or focus on the sign-in form
// starts the download; the gate waits for it under its loading state before
// it shows the screen. Operator JWTs live in sessionStorage, so every call
// runs client side through the operator BFF routes.

const organizations = keepLoaded(() => import("@/components/operator/ops-organizations-screen"))
const usage = keepLoaded(() => import("@/components/operator/ops-usage-screen"))
// The org detail and the scenario screens share one module.
const orgScenario = keepLoaded(() => import("@/components/operator/ops-org-scenario-screens"))

const OrganizationsContent = loadedOrLazy(organizations, (loaded) => loaded.OrganizationsContent)
const UsageContent = loadedOrLazy(usage, (loaded) => loaded.UsageContent)
const OrganizationContent = loadedOrLazy(orgScenario, (loaded) => loaded.OrganizationContent)
const ScenariosContent = loadedOrLazy(orgScenario, (loaded) => loaded.ScenariosContent)
const ScenarioContent = loadedOrLazy(orgScenario, (loaded) => loaded.ScenarioContent)

function OpsPortal({
  load,
  children,
}: {
  load: () => Promise<unknown>
  children: (session: ActiveOperatorSession) => ReactNode
}) {
  return (
    <OperatorSessionGate preloadScreen={load}>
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
    <OpsPortal load={organizations.load}>
      {(session) => <OrganizationsContent session={session} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}

export function OpsUsageScreen() {
  return <OpsPortal load={usage.load}>{(session) => <UsageContent session={session} />}</OpsPortal>
}

export function OpsOrganizationScreen({ organizationId, orgHostBase }: { organizationId: string; orgHostBase: string }) {
  return (
    <OpsPortal load={orgScenario.load}>
      {(session) => <OrganizationContent session={session} organizationId={organizationId} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}

export function OpsScenariosScreen() {
  return <OpsPortal load={orgScenario.load}>{(session) => <ScenariosContent session={session} />}</OpsPortal>
}

export function OpsScenarioScreen({ scenarioId, orgHostBase }: { scenarioId: string; orgHostBase: string }) {
  return (
    <OpsPortal load={orgScenario.load}>
      {(session) => <ScenarioContent session={session} scenarioId={scenarioId} orgHostBase={orgHostBase} />}
    </OpsPortal>
  )
}
