"use client"

import { useCallback, useRef, useState, type ReactNode } from "react"
import { ChevronLeftIcon, ChevronRightIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"

export function TableScroll({ children }: { children: ReactNode }) {
  const viewport = useRef<HTMLDivElement | null>(null)
  const [scroll, setScroll] = useState({ left: 0, max: 0 })
  const measure = useCallback(() => {
    const node = viewport.current
    if (node) setScroll({ left: node.scrollLeft, max: Math.max(0, node.scrollWidth - node.clientWidth) })
  }, [])
  const attach = useCallback((node: HTMLDivElement | null) => {
    viewport.current = node
    if (!node) return
    const observer = new ResizeObserver(measure)
    observer.observe(node)
    if (node.firstElementChild) observer.observe(node.firstElementChild)
    measure()
    return () => { observer.disconnect(); viewport.current = null }
  }, [measure])
  const move = (left: number) => {
    if (viewport.current) viewport.current.scrollLeft = Math.max(0, Math.min(scroll.max, left))
    measure()
  }
  return (
    <div className="min-w-0 max-w-full">
      <div
        ref={attach}
        role="region"
        aria-label="Scrollable table"
        tabIndex={0}
        onScroll={measure}
        onKeyDown={(event) => {
          if (event.target !== event.currentTarget) return
          if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
            event.preventDefault()
            move(scroll.left + (event.key === "ArrowRight" ? 80 : -80))
          }
        }}
        className="workspace-table-scroll max-h-[min(400px,50vh)] max-w-full overflow-auto scrollbar-none [&::-webkit-scrollbar]:hidden rounded-[var(--radius-card)] border border-[var(--color-border-default)] ops-scroll-region"
      >
        {children}
      </div>
      {scroll.max > 0 ? (
        <div className="mt-2 flex items-center gap-2">
          <Button variant="neutral" size="icon-sm" aria-label="Scroll table left" disabled={scroll.left <= 1} onClick={() => move(scroll.left - 240)}><ChevronLeftIcon aria-hidden="true" /></Button>
          <span className="text-[12px] text-[var(--color-body)]">Columns</span>
          <Input type="range" aria-label="Horizontal table position" min={0} max={scroll.max} value={scroll.left} onChange={(event) => move(Number(event.target.value))} className="h-4 flex-1 border-0 bg-transparent p-0 accent-[var(--color-accent)]" />
          <Button variant="neutral" size="icon-sm" aria-label="Scroll table right" disabled={scroll.left >= scroll.max - 1} onClick={() => move(scroll.left + 240)}><ChevronRightIcon aria-hidden="true" /></Button>
        </div>
      ) : null}
    </div>
  )
}
