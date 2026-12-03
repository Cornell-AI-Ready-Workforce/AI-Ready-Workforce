import { randomUUID } from "node:crypto"

// Arranges operator-owned state through the operator API, so a journey test
// starts on the screen it checks. The credentials are the runner's
// AIW_E2E_OPERATOR_EMAIL and AIW_E2E_OPERATOR_PASSWORD (`make e2e` sets them).
// Nothing here deletes an organization, because other runs share the stack.
const API = process.env.AIW_API_BASE_URL ?? "http://127.0.0.1:8881"
export const PLATFORM_ORIGIN = "http://localhost:3024"
export const orgOrigin = (slug: string) => `http://${slug}.localhost:3024`

export function operatorCredential(name: "AIW_E2E_OPERATOR_EMAIL" | "AIW_E2E_OPERATOR_PASSWORD"): string {
  const value = process.env[name]
  if (!value) throw new Error(`${name} must name an allowlisted operator credential for the API under test`)
  return value
}

async function call(path: string, init: { token?: string; method?: string; headers?: Record<string, string>; body?: BodyInit }) {
  const response = await fetch(API + path, {
    method: init.method ?? "GET",
    headers: { ...(init.token ? { Authorization: `Bearer ${init.token}` } : {}), ...init.headers },
    body: init.body,
  })
  const text = await response.text()
  if (!response.ok) throw new Error(`${init.method ?? "GET"} ${path} -> ${response.status}: ${text.slice(0, 300)}`)
  return text
}

const json = (body: unknown) => ({ headers: { "content-type": "application/json" }, body: JSON.stringify(body) })

type IssuedToken = { token: string; expiresAt: number }
const TOKEN_KEY = Symbol.for("aiw.e2e.operatorToken")
const REISSUE_BEFORE_MS = 5 * 60_000
const tokenCache = globalThis as { [TOKEN_KEY]?: Promise<IssuedToken> }

async function issueOperatorToken(): Promise<IssuedToken> {
  const text = await call("/v1/auth/operator-token", {
    method: "POST",
    ...json({ email: operatorCredential("AIW_E2E_OPERATOR_EMAIL"), password: operatorCredential("AIW_E2E_OPERATOR_PASSWORD") }),
  })
  const issued = JSON.parse(text) as { access_token: string; expires_at: string }
  return { token: issued.access_token, expiresAt: Date.parse(issued.expires_at) }
}

// The API allows 20 operator-token requests per minute from one address
// (rate_limit.py AUTH_TOKEN_RATE_LIMIT), and the portal sign-in tests share
// that budget. So a worker issues one token and reuses it for every helper call
// and seed until 5 minutes before it expires. The cache sits on globalThis
// because the runner loads a test file again after a failure.
export async function operatorToken(): Promise<string> {
  const cached = tokenCache[TOKEN_KEY]
  if (cached) {
    const issued = await cached.catch(() => undefined)
    if (issued && issued.expiresAt - Date.now() > REISSUE_BEFORE_MS) return issued.token
  }
  const next = issueOperatorToken()
  tokenCache[TOKEN_KEY] = next
  return (await next).token
}

// A fresh organization with password staff sign-in and the email domain `<slug>.example`.
export async function createOrganization(token: string, slug: string): Promise<{ id: string; name: string; domain: string }> {
  const name = `Portal Audit ${slug}`
  const domain = `${slug}.example`
  const text = await call("/v1/operator/organizations", { token, method: "POST", ...json({ name, slug, allowed_email_domain: domain }) })
  return { id: JSON.parse(text).organization_id as string, name, domain }
}

// Adds a staff account; the response carries its one-time setup link on the org host.
export async function addStaff(token: string, organizationId: string, email: string): Promise<string> {
  const text = await call(`/v1/operator/organizations/${organizationId}/staff`, {
    token,
    method: "POST",
    ...json({ email, role: "org_admin" }),
  })
  return JSON.parse(text).setup_url as string
}

// The id of a published library scenario the qa-stack bootstrap imports (qa_library_fixture.py).
export async function libraryScenarioId(token: string, name: string): Promise<string> {
  const items = JSON.parse(await call("/v1/operator/scenarios", { token })).items as { id: string; name: string }[]
  const scenario = items.find((item) => item.name === name)
  if (!scenario) throw new Error(`the scenario library has no ${name}: the qa-stack bootstrap imports it`)
  return scenario.id
}

// Assigns the scenario, uploads one employee row and returns that employee's personal link.
export async function employeeLink(token: string, organizationId: string, scenarioId: string, email: string): Promise<string> {
  const assign = json({ scenario_id: scenarioId })
  await call(`/v1/operator/organizations/${organizationId}/scenarios`, {
    token,
    method: "POST",
    headers: { ...assign.headers, "Idempotency-Key": randomUUID() },
    body: assign.body,
  })
  const form = new FormData()
  form.set("scenario_id", scenarioId)
  form.set("file", new Blob([`email\n${email}\n`], { type: "text/csv" }), "employees.csv")
  const batch = JSON.parse(await call(`/v1/operator/organizations/${organizationId}/employee-uploads`, {
    token,
    method: "POST",
    headers: { "Idempotency-Key": randomUUID() },
    body: form,
  }))
  const csv = await call(`/v1/operator/organizations/${organizationId}/employee-uploads/${batch.id}/links.csv`, { token })
  const row = csv.trim().split(/\r?\n/).slice(1).find((line) => line.startsWith(`${email},`))
  if (!row) throw new Error(`links.csv has no row for ${email}`)
  return row.slice(email.length + 1)
}
