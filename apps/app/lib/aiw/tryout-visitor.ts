export const TRYOUT_VISITOR_COOKIE = "aiw_open_visitor"
export const TRYOUT_VISITOR_HEADER = "x-aiw-tryout-visitor"
export const TRYOUT_VISITOR_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/

export function tryoutVisitorCookieOptions() {
  return {
    httpOnly: true,
    secure: process.env.NODE_ENV === "production",
    sameSite: "lax" as const,
    path: "/tryout",
    maxAge: 30 * 24 * 60 * 60,
  }
}
