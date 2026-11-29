import { cookies, headers } from "next/headers"
import Link from "next/link"

import { buttonVariants } from "@/components/ui/button-variants"
import { ERROR_PAGE_COPY } from "@/lib/error-page-copy"
import { STAFF_SESSION_COOKIE } from "@/lib/staff-session"

// The 404 page's only action. The proxy sets x-aiw-org-slug only after it
// verified the organization host; with a staff session cookie the dashboard is
// the useful next step. Request-time data, so app/not-found.tsx streams this
// behind <Suspense> and the rest of the page stays prerendered.
export default async function NotFoundDashboardAction() {
  const [headerStore, cookieStore] = await Promise.all([headers(), cookies()])
  if (!headerStore.get("x-aiw-org-slug") || !cookieStore.has(STAFF_SESSION_COOKIE)) return null
  return (
    <Link href="/dashboard" className={buttonVariants({ variant: "primary", size: "portal", className: "max-[480px]:w-full" })}>
      {ERROR_PAGE_COPY["not-found"].action}
    </Link>
  )
}
