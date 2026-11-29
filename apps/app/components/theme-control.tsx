"use client"

import { useSyncExternalStore } from "react"
import { MoonIcon, SunIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import {
  isThemePreference,
  setThemePreference,
  subscribeToThemeChanges,
  themeSnapshot,
  type ResolvedTheme,
  type ThemePreference,
} from "@/lib/theme"
import { cn } from "@/lib/utils"

const SERVER_SNAPSHOT = "system:light"

export function useTheme(): { preference: ThemePreference; resolved: ResolvedTheme } {
  const snapshot = useSyncExternalStore(subscribeToThemeChanges, themeSnapshot, () => SERVER_SNAPSHOT)
  const [preference, resolved] = snapshot.split(":")
  return {
    preference: isThemePreference(preference) ? preference : "system",
    resolved: resolved === "dark" ? "dark" : "light",
  }
}

// Owner pick 2026-08-24: a single sun/moon icon button replaces the
// three-option dropdown. The preference still defaults to system; the first
// click pins the opposite of the resolved theme and clicks alternate from there.
// The icons cross-rotate on toggle (motion suppressed under
// prefers-reduced-motion). The "Soft halo" behind the icon is superseded by the
// owner's quiet-control pick of 2026-09-19.
export function ThemeControl({ className }: { className?: string }) {
  const { resolved } = useTheme()

  return (
    <Button
      type="button"
      variant="quiet"
      size="icon-sm"
      aria-label={resolved === "dark" ? "Switch to light theme" : "Switch to dark theme"}
      onClick={() => setThemePreference(resolved === "dark" ? "light" : "dark")}
      className={cn("relative size-[30px] p-0", className)}
    >
      <SunIcon
        aria-hidden="true"
        className={cn(
          "absolute size-4 text-[var(--color-body)] transition-all duration-300 motion-reduce:transition-none",
          resolved === "dark" ? "-rotate-90 scale-0 opacity-0" : "rotate-0 scale-100 opacity-100",
        )}
      />
      <MoonIcon
        aria-hidden="true"
        className={cn(
          "absolute size-4 text-[var(--color-body)] transition-all duration-300 motion-reduce:transition-none",
          resolved === "dark" ? "rotate-0 scale-100 opacity-100" : "rotate-90 scale-0 opacity-0",
        )}
      />
    </Button>
  )
}
