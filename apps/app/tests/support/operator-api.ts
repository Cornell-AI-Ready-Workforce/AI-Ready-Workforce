import { randomUUID } from "node:crypto"
import { existsSync, readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"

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
const REISSUE_BEFORE_MS = 5 * 60_000
const tokenCache = globalThis as { [key: symbol]: Promise<IssuedToken> | undefined }

async function issueOperatorToken(): Promise<IssuedToken> {
  const text = await call("/v1/auth/operator-token", {
    method: "POST",
    ...json({ email: operatorCredential("AIW_E2E_OPERATOR_EMAIL"), password: operatorCredential("AIW_E2E_OPERATOR_PASSWORD") }),
  })
  const issued = JSON.parse(text) as { access_token: string; expires_at: string }
  return { token: issued.access_token, expiresAt: Date.parse(issued.expires_at) }
}

// The seeder's local env: the runner's environment first, then the first of
// apps/api/.env.local and apps/api/.env that exists. This repeats
// seed_qa_session.py load_local_runtime_env on purpose, because the token
// issued here must name the user and organization the seeder would name.
const SEEDER_ENV_FILES = ["../../../api/.env.local", "../../../api/.env"].map((entry) => fileURLToPath(new URL(entry, import.meta.url)))
function seederEnv(name: string): string | undefined {
  if (process.env[name] !== undefined) return process.env[name]
  const file = SEEDER_ENV_FILES.find((entry) => existsSync(entry))
  if (!file) return undefined
  for (const raw of readFileSync(file, "utf8").split(/\r?\n/)) {
    const line = raw.trim()
    if (!line || line.startsWith("#") || !line.includes("=")) continue
    const key = line.slice(0, line.indexOf("=")).trim()
    let value = line.slice(line.indexOf("=") + 1).trim()
    if (value.length >= 2 && value[0] === value.at(-1) && (value[0] === "'" || value[0] === '"')) value = value.slice(1, -1)
    if (key === name) return value
  }
  return undefined
}

// The admin token the seeder would mint (generation_tooling.py
// client_from_args and issue_role_token), with the same user and organization.
async function issueAdminToken(): Promise<IssuedToken> {
  const bootstrap = seederEnv("AIW_BOOTSTRAP_TOKEN")
  if (!bootstrap) throw new Error("AIW_BOOTSTRAP_TOKEN must hold the bootstrap token of the API under test")
  const text = await call("/v1/auth/token", {
    method: "POST",
    headers: { "content-type": "application/json", "X-Bootstrap-Token": bootstrap },
    body: JSON.stringify({
      role: "admin",
      user_id: seederEnv("AIW_GENERATION_OPERATOR_USER_ID") ?? "generation-operator",
      tenant_id: seederEnv("AIW_DEV_ORGANIZATION_ID") ?? "org_aiw-demo",
      expires_in_seconds: 3600,
    }),
  })
  const issued = JSON.parse(text) as { access_token: string; expires_at: string }
  return { token: issued.access_token, expiresAt: Date.parse(issued.expires_at) }
}

// The API allows 20 token requests per minute from one address
// (rate_limit.py AUTH_TOKEN_RATE_LIMIT), for operator and bootstrap tokens
// alike, and the portal sign-in tests share that budget. So a worker issues
// one token of each kind and reuses it for every helper call and seed until 5
// minutes before it expires. The cache sits on globalThis because the runner
// loads a test file again after a failure.
async function sharedToken(key: symbol, issue: () => Promise<IssuedToken>): Promise<string> {
  const cached = tokenCache[key]
  if (cached) {
    const issued = await cached.catch(() => undefined)
    if (issued && issued.expiresAt - Date.now() > REISSUE_BEFORE_MS) return issued.token
  }
  const next = issue()
  tokenCache[key] = next
  return (await next).token
}

export const operatorToken = () => sharedToken(Symbol.for("aiw.e2e.operatorToken"), issueOperatorToken)
export const adminToken = () => sharedToken(Symbol.for("aiw.e2e.adminToken"), issueAdminToken)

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
