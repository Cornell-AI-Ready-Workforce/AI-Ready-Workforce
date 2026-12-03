// Operator portal routes and org hosts. A plain module, so the screen modules
// that import them export only components.

export const ORGANIZATIONS_HREF = "/operator"
export const SCENARIOS_HREF = "/operator/scenarios"
export const USAGE_HREF = "/operator/usage"

export const detailHref = (organizationId: string) => `${ORGANIZATIONS_HREF}/organizations/${encodeURIComponent(organizationId)}`

/** `orgHostBase` comes from the server page, which alone can read AIW_APP_BASE_DOMAIN. */
export const orgHost = (slug: string, orgHostBase: string) => `${slug}.${orgHostBase}`
