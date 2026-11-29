import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterAll, beforeAll, describe, expect, it } from "vitest"

import { Tabs, TabsIndicator, TabsList, TabsTrigger } from "@/components/ui/tabs"

// jsdom has no layout. Base UI reads the active tab's box from offsetLeft,
// offsetTop, offsetWidth and offsetHeight, so each tab states its box in
// data attributes and these getters return it.
const LAYOUT_PROPS = ["offsetLeft", "offsetTop", "offsetWidth", "offsetHeight"] as const
const saved = new Map<string, PropertyDescriptor | undefined>()

beforeAll(() => {
  for (const prop of LAYOUT_PROPS) {
    saved.set(prop, Object.getOwnPropertyDescriptor(HTMLElement.prototype, prop))
    Object.defineProperty(HTMLElement.prototype, prop, {
      configurable: true,
      get(this: HTMLElement) {
        return Number(this.dataset[prop] ?? 0)
      },
    })
  }
})

afterAll(() => {
  for (const prop of LAYOUT_PROPS) {
    const descriptor = saved.get(prop)
    if (descriptor) Object.defineProperty(HTMLElement.prototype, prop, descriptor)
  }
})

function Segmented() {
  return (
    <Tabs defaultValue="preview">
      <TabsList aria-label="File modes" className="relative isolate">
        <TabsTrigger value="preview" data-offset-left="3" data-offset-top="3" data-offset-width="72" data-offset-height="30">
          Preview
        </TabsTrigger>
        <TabsTrigger value="history" data-offset-left="75" data-offset-top="3" data-offset-width="64" data-offset-height="30">
          History
        </TabsTrigger>
        <TabsIndicator data-testid="indicator" />
      </TabsList>
    </Tabs>
  )
}

describe("TabsIndicator", () => {
  it("moves one shared background to the active tab's position and width", async () => {
    render(<Segmented />)
    const indicator = screen.getByTestId("indicator")

    await waitFor(() => expect(indicator.style.getPropertyValue("--active-tab-left")).toBe("3px"))
    expect(indicator.style.getPropertyValue("--active-tab-width")).toBe("72px")
    expect(indicator).toBeVisible()

    fireEvent.click(screen.getByRole("tab", { name: "History" }))

    await waitFor(() => expect(indicator.style.getPropertyValue("--active-tab-left")).toBe("75px"))
    expect(indicator.style.getPropertyValue("--active-tab-width")).toBe("64px")
    expect(indicator.style.getPropertyValue("--active-tab-top")).toBe("3px")
  })

  it("is instant under reduced motion", () => {
    render(<Segmented />)
    // jsdom does not evaluate media queries; the class carries the contract.
    expect(screen.getByTestId("indicator")).toHaveClass("motion-reduce:transition-none")
    expect(screen.getByRole("tab", { name: "History" })).toHaveClass("motion-reduce:transition-none")
  })
})
