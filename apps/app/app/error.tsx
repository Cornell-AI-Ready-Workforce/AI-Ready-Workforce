"use client"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"

export default function RootError({
  retry,
}: {
  error: Error & { digest?: string }
  retry: () => void
}) {
  return (
    <main className="mx-auto flex min-h-screen max-w-xl items-center px-6">
      <Alert>
        <AlertTitle>Service temporarily unavailable</AlertTitle>
        <AlertDescription className="mt-3">
          <Button variant="primary" size="sm" onClick={retry}>Try again</Button>
        </AlertDescription>
      </Alert>
    </main>
  )
}
