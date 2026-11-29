import { notFound } from "next/navigation"

export function requireNonProductionDevSurface(): void {
  if (process.env.NODE_ENV === "production") {
    notFound()
  }
}
