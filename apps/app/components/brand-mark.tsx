import Image from "next/image"

import { cn } from "@/lib/utils"

interface BrandMarkProps {
  className?: string
  /** Logo alone, with no surface tile or padding (workspace top bar). */
  bare?: boolean
}

export function BrandMark({ className, bare = false }: BrandMarkProps) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-flex shrink-0 items-center justify-center overflow-hidden",
        !bare && "rounded-[4px] bg-[var(--color-surface-sunken)] p-1",
        className,
      )}
      data-testid="brand-mark"
    >
      <Image
        src="/brand/logo.png"
        alt=""
        width={64}
        height={64}
        unoptimized
        className="h-full w-full object-contain"
        sizes="32px"
      />
    </span>
  )
}
