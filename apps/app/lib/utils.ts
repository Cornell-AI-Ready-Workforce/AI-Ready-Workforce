import { clsx, type ClassValue } from "clsx"
import { extendTailwindMerge } from "tailwind-merge"

// Register the portal type scale (globals.css `--text-portal-*`) as font
// sizes. Without it tailwind-merge reads `text-portal-body` as a text colour
// and drops a colour class merged with it.
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["portal-hero", "portal-h1", "portal-stat", "portal-h2", "portal-body", "portal-small", "portal-label", "portal-micro"],
    },
  },
})

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}
