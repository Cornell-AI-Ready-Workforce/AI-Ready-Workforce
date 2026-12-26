import { render, screen, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { CategoryUsageChart } from "@/components/operator/ops-usage-charts"
import { ZERO_METRIC } from "@/components/operator/ops-usage-format"
import type { OperatorSpendDaily } from "@/lib/aiw/types"

function day(spend: string): OperatorSpendDaily {
  const metric = { ...ZERO_METRIC, spend_usd: spend }
  return { date: "2026-09-02", total: metric, by_category: { feedback: metric } }
}

/** Gives every chart a size, because jsdom has no layout. */
class SizedObserver implements ResizeObserver {
  constructor(private readonly callback: ResizeObserverCallback) {}
  observe(target: Element) {
    const entry = { target, contentRect: new DOMRect(0, 0, 400, 148) } as ResizeObserverEntry
    this.callback([entry], this)
  }
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", SizedObserver)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe("CategoryUsageChart", () => {
  it("prints the maximum of its own scale", async () => {
    render(<CategoryUsageChart days={[day("18.5")]} category="feedback" metric="spend" />)

    expect(await within(screen.getByRole("img")).findByText("$20.00")).toBeInTheDocument()
  })

  it("prints a maximum below one cent as <$0.01", async () => {
    render(<CategoryUsageChart days={[day("0.0032")]} category="feedback" metric="spend" />)

    expect(await within(screen.getByRole("img")).findByText("<$0.01")).toBeInTheDocument()
  })

  it("prints no maximum when the category has no spend", async () => {
    render(<CategoryUsageChart days={[day("0")]} category="feedback" metric="spend" />)

    expect(await within(screen.getByRole("img")).findAllByText("Sep 2")).not.toHaveLength(0)
    expect(within(screen.getByRole("img")).queryByText(/\$/)).toBeNull()
  })
})
