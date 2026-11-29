// Owner-approved error-page copy (DESIGN.md §4 "Error pages"). Verbatim: the
// proxy-served HTML documents (lib/error-page-html.ts) and app/not-found.tsx
// both read it from here.

export const ERROR_PAGE_PRODUCT_NAME = "AI-Ready Workforce"

export const ERROR_PAGE_COPY = {
  "not-found": {
    title: "Page not found · AI-Ready Workforce",
    heading: "We cannot find this page",
    body: "Check the address that you received. If you think that this is an error, contact the administrator.",
    action: "Go to dashboard",
    code: "Error 404",
  },
  unavailable: {
    title: "Not available · AI-Ready Workforce",
    heading: "AI-Ready Workforce is not available now",
    body: "Our system has a temporary problem. Try again in one minute.",
    action: "Try again",
    code: "Error 503",
  },
  "wrong-organization": {
    title: "Different organization · AI-Ready Workforce",
    heading: "You are signed in to a different organization",
    body: "Sign out first. Then sign in with an account for this organization.",
    action: "Sign out",
    pendingAction: "Signing out",
    failure: "We cannot sign you out. Try again.",
    code: "Error 403",
  },
} as const
