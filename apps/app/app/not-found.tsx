import type { Metadata } from "next"
import Image from "next/image"
import { Suspense } from "react"

import { Card } from "@/components/ui/card"
import { ERROR_PAGE_COPY, ERROR_PAGE_PRODUCT_NAME } from "@/lib/error-page-copy"
import logo from "@/public/brand/logo.png"

import NotFoundDashboardAction from "./not-found-dashboard-action"

const copy = ERROR_PAGE_COPY["not-found"]

export const metadata: Metadata = { title: copy.title }

// Every 404 (DESIGN.md §4 "Error pages"). The same card as the proxy-served
// 503 and 403 documents in lib/error-page-html.ts, in the portal register.
export default function NotFound() {
  return (
    <main
      data-register="portal"
      className="grid min-h-dvh place-items-center bg-[var(--color-canvas)] px-4 py-[72px] max-[480px]:py-10 max-[480px]:[place-items:start_center]"
    >
      <Card
        size="portal"
        className="w-[min(420px,100%)] animate-in items-center gap-[22px] text-center duration-180 ease-[cubic-bezier(0.4,0,0.2,1)] fade-in slide-in-from-bottom-1 motion-reduce:animate-none"
      >
        <div className="flex items-center gap-2.5">
          {/* The BrandMark tile with the bundled logo: on an unknown or missing
              organization host the proxy answers /brand/logo.png with a 404, but
              every host serves /_next/static. The logo is not inline, because Next
              puts this page's markup in every document. */}
          <span
            aria-hidden="true"
            className="inline-flex size-[34px] shrink-0 items-center justify-center overflow-hidden rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-white p-1"
          >
            <Image src={logo.src} alt="" width={68} height={68} unoptimized className="size-full object-contain" />
          </span>
          <b className="font-semibold text-[var(--color-heading)]">{ERROR_PAGE_PRODUCT_NAME}</b>
        </div>
        <div className="flex flex-col gap-2">
          <h1 className="m-0 text-[25px] leading-[1.25] font-semibold tracking-[-0.01em] text-balance text-[var(--color-heading)]">
            {copy.heading}
          </h1>
          <p className="m-0 text-pretty text-[var(--color-body)]">{copy.body}</p>
        </div>
        <Suspense fallback={null}>
          <NotFoundDashboardAction />
        </Suspense>
        <p className="m-0 font-mono text-portal-micro text-[var(--color-body)] tabular-nums">{copy.code}</p>
      </Card>
    </main>
  )
}
