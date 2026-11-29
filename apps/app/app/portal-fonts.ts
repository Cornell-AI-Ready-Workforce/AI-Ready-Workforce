import localFont from "next/font/local"

// Portal and candidate register fonts (WS23, L609; DESIGN.md §1). Latin
// variable subsets from @fontsource-variable 5.3.0, OFL (licenses in ./fonts).
// Local files keep builds offline. The root layout sets both variables on
// <html> so overlays portaled to <body> resolve them; the portal and candidate
// registers map --font-sans / --font-geist-mono to them. `preload: false`
// keeps routes outside both registers from fetching fonts they never use.
// next/font needs literal options, so the fallback stacks repeat
// registers.portal.fontFamily in tokens.ts.
export const portalSans = localFont({
  src: "./fonts/hanken-grotesk-latin-wght-normal.woff2",
  weight: "100 900",
  display: "swap",
  preload: false,
  variable: "--font-hanken-grotesk",
  fallback: ["system-ui", "-apple-system", "Segoe UI", "Roboto", "Arial", "sans-serif"],
})

export const portalMono = localFont({
  src: "./fonts/jetbrains-mono-latin-wght-normal.woff2",
  weight: "100 800",
  display: "swap",
  preload: false,
  variable: "--font-jetbrains-mono",
  // An Arial-metric fallback would render IDs proportionally while loading.
  adjustFontFallback: false,
  fallback: ["ui-monospace", "SF Mono", "Menlo", "Consolas", "monospace"],
})
